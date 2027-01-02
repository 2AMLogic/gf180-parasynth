// voice_shared/osc_2x_saw_bank.v -- the 2x oscillator bank on ONE datapath (issue #1048).
//
// A drop-in for ../osc_2x_saw_bank.v: same module name, same ports, same
// arithmetic, and for the saw the same latency or less. ../osc_2x_saw_bank.v
// builds three complete paths (osc_2x_saw_path) and voice_dp.v uses one at a
// time; inside each path polyblep_saw_pair.v evaluates both sub-steps and both
// edge windows in parallel. Here there is one window unit, one 18 x 18 signed
// multiplier and one accumulator; only the decimator history is per oscillator.
// Select it by listing this file INSTEAD of ../osc_2x_saw_bank.v,
// osc_2x_saw_path.v, polyblep_saw_pair.v, osc_substep_pair.v and
// decimate_2x_tm_sym.v (tools/verify_voice_shared.py; docs/voice-area-options.md).
// The Arty image compiles the originals and is not affected.
//
// Schedule, one multiply per cycle, starting IN the frame_valid cycle:
//   sub-step 0 then sub-step 1, each: 2 cycles per OPEN PolyBLEP window
//       (frac * r, then s * s), or 1 cycle if none is open; the corrected,
//       scaled sample enters the history at the end of its last cycle
//   16 cycles of the 31-tap symmetric decimator (15 pairs and the centre)
// The saw opens at most one window per sub-step: 2 + 2 + 16 = 20 cycles, what
// the original takes in every frame; 18 when no window is open. A rectangle
// (VOICE_PULSE_2X) can open two per sub-step: 24 at most.
// The caller must hold select, phase*, inc*, sh*, r*, rectangular and duty from
// frame_valid to out_valid, as voice_dp.v does (it waits in S_OSCWAIT).
//
// History: the decimator keeps 31 sub-samples per oscillator. Even taps only
// ever see sub-step 1 and odd taps sub-step 0, so each oscillator has an even
// and an odd chain, each folded at its centre: the newer half rotates towards
// its tail and the older half towards its head, so the two words of a symmetric
// pair are always at fixed positions and no 31:1 read mux exists. After a pass
// the older half is one step short of a full turn, which leaves the word to be
// dropped at its head, where the next frame's hand-over word replaces it.
// Each word carries a VALID bit. Reset clears only those; a word that has not
// been written since reset reads as zero, which is what a cleared history is.
//
// Negative controls: INJECT_BUG_OSC2X_BANK_CROSSTALK (every oscillator uses
// oscillator 0's history), INJECT_BUG_OSC2X_BANK_LASTPAIR (the older half turns
// one step too far, so every later frame pairs the wrong words), plus the
// original's VOICE_OSC2X_HEADROOM and VOICE_PULSE2X_RECT_HEADROOM.
`default_nettype none
module osc_2x_saw_bank(
    input wire clk, input wire rst_n, input wire frame_valid, input wire [1:0] select,
    input wire [23:0] phase0, phase1, phase2, input wire [23:0] inc0, inc1, inc2,
    input wire rectangular, input wire [23:0] duty,
    input wire [4:0] sh0, sh1, sh2, input wire [15:0] r0, r1, r2,
    output reg out_valid, output reg signed [15:0] out_sample);

    // ---- the selected oscillator ---------------------------------------------
    wire [23:0] phase = (select == 0) ? phase0 : (select == 1) ? phase1 : phase2;
    wire [23:0] inc   = (select == 0) ? inc0   : (select == 1) ? inc1   : inc2;
    wire [4:0]  sh    = (select == 0) ? sh0    : (select == 1) ? sh1    : sh2;
    wire [15:0] recip = (select == 0) ? r0     : (select == 1) ? r1     : r2;
    wire [23:0] step  = inc >> 1;                       // the 96 kHz increment
    wire [4:0]  shift = (sh == 0) ? 5'd0 : sh - 5'd1;

    // ---- sequencer -------------------------------------------------------------
    reg        busy;
    reg        sub;                                     // sub-step 0 or 1
    reg        edge2;                                   // the rectangle's second edge
    reg        sq;                                      // second multiply of a window
    reg        fir;
    reg [3:0]  tap;                                     // 0..7 even pairs, 8..14 odd pairs, 15 centre
    reg [15:0] u_r;
    reg signed [18:0] corr_r;                           // the first edge's correction
    wire blep_phase = (frame_valid && !busy) || (busy && !fir);

    // ---- the one window unit ---------------------------------------------------
`ifdef VOICE_PULSE_2X
    wire rect = rectangular;
`else
    wire rect = 1'b0;
`endif
    wire [23:0] p_sub  = sub ? phase + step : phase;
    wire [23:0] p_edge = p_sub - duty;
    wire [23:0] p_win  = edge2 ? p_edge : p_sub;
    wire [24:0] q_win  = 25'h1000000 - {1'b0, p_win};
    wire        p_open = p_win < step;
    wire        q_open = q_win < {1'b0, step};
    wire        open   = p_open | q_open;
    wire        open2  = rect && ((p_edge < step) || ((25'h1000000 - {1'b0, p_edge}) < {1'b0, step}));
    wire [23:0] x_win  = p_open ? p_win : q_win[23:0];
    wire [39:0] xs     = (shift == 0) ? {1'b0, x_win, 15'b0} << 1 : {1'b0, x_win, 15'b0} >> shift;
    wire [16:0] s      = 17'h10000 - {1'b0, u_r};

    // ---- the history -------------------------------------------------------------
    reg [15:0] ea [0:23], eb [0:23];                    // even chain, newer / older half, 8 words each
    reg [15:0] oa [0:20], ob [0:20];                    // odd chain, 7 words each
    reg [15:0] oc [0:2];                                // odd chain's centre
    reg [7:0]  eav [0:2], ebv [0:2];
    reg [6:0]  oav [0:2], obv [0:2];
    reg        ocv [0:2];
`ifdef INJECT_BUG_OSC2X_BANK_CROSSTALK
    wire [1:0] ch = 2'd0;
`else
    wire [1:0] ch = select;
`endif
    wire [4:0] e0 = {ch, 3'b0};
    wire [4:0] o0 = {1'b0, ch, 2'b0} + {1'b0, ch, 1'b0} + {3'b0, ch};   // 7 * ch
    wire signed [15:0] ea_t = ea[e0 + 5'd7] & {16{eav[ch][7]}};
    wire signed [15:0] eb_h = eb[e0]        & {16{ebv[ch][0]}};
    wire signed [15:0] oa_t = oa[o0 + 5'd6] & {16{oav[ch][6]}};
    wire signed [15:0] ob_h = ob[o0]        & {16{obv[ch][0]}};
    wire signed [15:0] oc_w = oc[ch]        & {16{ocv[ch]}};
    wire even = !tap[3];
    wire signed [16:0] pair = (tap == 4'd15) ? {oc_w[15], oc_w}
                            : even ? $signed({ea_t[15], ea_t}) + $signed({eb_h[15], eb_h})
                                   : $signed({oa_t[15], oa_t}) + $signed({ob_h[15], ob_h});
    // the taps in the order the chains present them: centre outwards
    reg signed [15:0] h;
    always @* case (tap)
        4'd0:  h =  16'sd10175;  4'd1:  h = -16'sd2819;  4'd2:  h =  16'sd1133;  4'd3:  h = -16'sd397;
        4'd4:  h =  16'sd72;     4'd5:  h =  16'sd34;    4'd6:  h = -16'sd44;    4'd7:  h =  16'sd39;
        4'd8:  h =  16'sd1544;   4'd9:  h = -16'sd1296;  4'd10: h =  16'sd957;   4'd11: h = -16'sd609;
        4'd12: h =  16'sd323;    4'd13: h = -16'sd138;   4'd14: h =  16'sd54;    default: h = 16'sd14712;
    endcase

    // ---- the one multiplier --------------------------------------------------------
    wire signed [17:0] ma = fir ? {pair[16], pair} : sq ? {1'b0, s} : {2'b0, xs[15:0]};
    wire signed [17:0] mb = fir ? {{2{h[15]}}, h}  : sq ? {1'b0, s} : {2'b0, recip};
    wire signed [35:0] mr = ma * mb;

    // ---- the corrected, saturated, scaled sub-sample --------------------------------
    wire signed [18:0] c  = (open && sq) ? {3'b0, mr[32:17]} : 19'sd0;
    wire signed [18:0] corr = p_open ? -c : c;           // the window's signed correction
    wire signed [18:0] base = rect ? ((p_sub < duty) ? 19'sd32767 : -19'sd32768)
                                   : {{3{~p_sub[23]}}, ~p_sub[23], p_sub[22:8]};
    wire signed [18:0] raw  = rect ? (edge2 ? base + corr_r - corr : base + corr) : base - corr;
    wire signed [15:0] sat  = (raw > 19'sd32767) ? 16'sd32767 : (raw < -19'sd32768) ? -16'sd32768 : raw[15:0];
    // x * 27853: 32768 - 4096 - 3 * 273
    wire signed [32:0] sx   = {{17{sat[15]}}, sat};
    wire signed [32:0] sx3  = sx + (sx <<< 1);
    wire signed [32:0] sx819 = sx3 + (sx3 <<< 4) + (sx3 <<< 8);
`ifdef INJECT_BUG_VOICE_OSC2X_HEADROOM
    wire signed [32:0] saw_scaled = (sx <<< 15) - sx;
`else
    wire signed [32:0] saw_scaled = (sx <<< 15) - (sx <<< 12) - sx819;
`endif
`ifdef VOICE_PULSE_2X
`ifdef INJECT_BUG_VOICE_PULSE2X_RECT_HEADROOM
    wire signed [32:0] rect_scaled = (sx <<< 15) - (sx <<< 12) - sx819;
`else
    wire signed [32:0] rect_scaled = sx * 33'sd24248;
`endif
    wire signed [15:0] scaled = rect ? rect_scaled[30:15] : saw_scaled[30:15];
`else
    wire signed [15:0] scaled = saw_scaled[30:15];
`endif

    // this window's work ends in its first cycle if it is shut, else in its second
    wire win_end = blep_phase && (sq || !open);
    wire sub_end = win_end && (edge2 || !rect || !open2);
    wire put_odd  = sub_end && !sub;
    wire put_even = sub_end &&  sub;

    // ---- accumulator and output --------------------------------------------------------
    reg  signed [32:0] acc;                              // sum |h| * 2^15 < 2^31
    wire signed [32:0] sum = acc + mr[32:0];
    wire signed [17:0] y   = sum >>> 15;

    integer i, n;
    always @(posedge clk) begin
        out_valid <= 1'b0;
        if (!rst_n) begin
            busy <= 1'b0; sub <= 1'b0; edge2 <= 1'b0; sq <= 1'b0; fir <= 1'b0; tap <= 4'd0;
            acc <= 0; out_sample <= 0; u_r <= 0; corr_r <= 0;
            for (i = 0; i < 3; i = i + 1) begin
                eav[i] <= 0; ebv[i] <= 0; oav[i] <= 0; obv[i] <= 0; ocv[i] <= 1'b0;
            end
        end else if (blep_phase) begin
            busy <= 1'b1;
            if (!win_end) begin u_r <= mr[30:15]; sq <= 1'b1; end
            else begin
                sq <= 1'b0;
                if (!sub_end) begin corr_r <= corr; edge2 <= 1'b1; end
                else begin
                    edge2 <= 1'b0; sub <= 1'b1; corr_r <= 0;
                    if (sub) begin fir <= 1'b1; tap <= 4'd0; acc <= 0; end
                end
            end
        end else if (fir) begin
            acc <= sum; tap <= tap + 4'd1;
            if (tap == 4'd15) begin
                busy <= 1'b0; fir <= 1'b0; sub <= 1'b0;
                out_valid <= 1'b1;
                out_sample <= (y > 18'sd32767) ? 16'sd32767 : (y < -18'sd32768) ? -16'sd32768 : y[15:0];
            end
        end

        // the chains. No reset on the words: the valid bits are the reset.
        for (n = 0; n < 3; n = n + 1) if (ch == n[1:0]) begin
            if (put_even || (fir && even)) begin          // newer even half: towards the tail
                for (i = 1; i < 8; i = i + 1) ea[8*n + i] <= ea[8*n + i - 1];
                ea[8*n] <= put_even ? scaled : ea[8*n + 7];
                if (rst_n) eav[n] <= {eav[n][6:0], put_even | eav[n][7]};
            end
            if (put_even) begin eb[8*n] <= ea[8*n + 7]; if (rst_n) ebv[n][0] <= eav[n][7]; end
`ifdef INJECT_BUG_OSC2X_BANK_LASTPAIR
            else if (fir && even) begin
`else
            else if (fir && even && tap != 4'd7) begin    // older even half: towards the head, 7 of 8
`endif
                for (i = 0; i < 7; i = i + 1) eb[8*n + i] <= eb[8*n + i + 1];
                eb[8*n + 7] <= eb[8*n];
                if (rst_n) ebv[n] <= {ebv[n][0], ebv[n][7:1]};
            end
            if (put_odd || (fir && !even && tap != 4'd15)) begin
                for (i = 1; i < 7; i = i + 1) oa[7*n + i] <= oa[7*n + i - 1];
                oa[7*n] <= put_odd ? scaled : oa[7*n + 6];
                if (rst_n) oav[n] <= {oav[n][5:0], put_odd | oav[n][6]};
            end
            if (put_odd) begin
                oc[n] <= oa[7*n + 6]; ob[7*n] <= oc[n];
                if (rst_n) begin ocv[n] <= oav[n][6]; obv[n][0] <= ocv[n]; end
            end else if (fir && !even && tap != 4'd15 && tap != 4'd14) begin
                for (i = 0; i < 6; i = i + 1) ob[7*n + i] <= ob[7*n + i + 1];
                ob[7*n + 6] <= ob[7*n];
                if (rst_n) obv[n] <= {obv[n][0], obv[n][6:1]};
            end
        end
    end
endmodule
`default_nettype wire
