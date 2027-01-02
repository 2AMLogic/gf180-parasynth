// voice_shared/rate_conv_2x.v -- the 2x filter's rate converter, bit-serial (issue #1048).
//
// A drop-in for ../rate_conv_2x.v: same module name, ports and arithmetic, and
// the same zero-latency outputs, PROVIDED the strobes are spaced as voice_dp.v
// spaces them (below). The original multiplies all 41 taps by 31-bit
// coefficients in parallel, every cycle, for results that are read once a frame.
//
// What makes the serial form possible without touching voice_dp.v:
//   y_out   depends only on samples already accepted: the newest pair meets
//           taps 0 and 40, which are zero. It is computed after decim_valid and
//           held until the next one.
//   x_even  is one tap on a sample ten frames old.
//   x_odd   depends on the sample arriving NOW through one small coefficient
//           only; the other nineteen terms are computed beforehand.
//
// The sums are distributed arithmetic, least significant bit first. Each delay
// line is one long shift register; 16 (or 19) single-bit shifts both present
// every sample's bits at fixed taps and advance the line by one sample, so
// there is no read mux and no multiplier. Samples of a symmetric pair are added
// bit-serially; the ten pair bits and the centre bit address two small tables
// of coefficient sums. The sign bit is inverted on the way in (offset binary)
// and the last, carry-only cycle takes the offset back out.
//
// Timing contract, checked in simulation by the monitor at the end of this file:
// after decim_valid the engine is busy for 37 cycles (20 for the decimator, 17
// for the interpolator); neither strobe may come while it is. voice_dp.v gives one
// interp_valid, then one decim_valid, per frame.
//
// Each sample has a VALID bit; reset clears those and not the samples.
// Negative controls: INJECT_BUG_RATE_CONV_2X_CLAMP (the original's),
// INJECT_BUG_RATE_CONV_2X_SIGN (the offset is never taken back out),
// INJECT_BUG_RATE_CONV_2X_NEWEST (x_odd omits the arriving sample).
`default_nettype none
module rate_conv_2x (
    input wire clk, input wire rst_n,
    input wire interp_valid, input wire signed [15:0] x_in,
    output wire signed [16:0] x_even, output wire signed [16:0] x_odd,
    input wire decim_valid, input wire signed [18:0] y_even, y_odd,
    output reg signed [18:0] y_out
);
    // ---- the delay lines, bit-serial: word j occupies [W*j +: W], newest first ------
    reg [303:0] xl;  reg [18:0] xv;                    // x[1] .. x[19] of the NEXT frame
    reg [379:0] y1l; reg [19:0] y1v;                   // y_odd history, 20 words
    reg [189:0] y0l; reg [9:0]  y0v;                   // y_even history, 10 words

    // ---- engine ------------------------------------------------------------------------
    reg        run, xsel;                               // xsel: 0 decimator pass, 1 interpolator pass
    reg [4:0]  bitn;
    reg [10:0] cy;                                      // the pair adders' carries, and the centre's
    reg signed [32:0] a;                                // the running sum's high part
    reg [16:0] lo;                                      // the interpolator pass's low bits
    wire [4:0] last  = xsel ? 5'd16 : 5'd19;
    wire       ext   = bitn == last;                    // the carry-only cycle
    wire       sgn   = bitn == last - 5'd1;             // the sign bits are on the taps
    wire       shift = run && !ext;

    // one shift of a line: every word moves one place down, its low bit going
    // to the top of the next older word; word 0 refills with zeros
    wire [303:0] xl_next; wire [379:0] y1l_next; wire [189:0] y0l_next;
    wire [19:0] yb, xb;
    genvar j;
    generate
        for (j = 0; j < 20; j = j + 1) begin : g_yb
            assign yb[j] = y1l[19*j] & y1v[j];
        end
        for (j = 0; j < 19; j = j + 1) begin : g_xs
            if (j == 0) assign xl_next[15:0] = {1'b0, xl[15:1]};
            else        assign xl_next[16*j +: 16] = {xl[16*(j-1)], xl[16*j+1 +: 15]};
        end
        for (j = 0; j < 20; j = j + 1) begin : g_y1s
            if (j == 0) assign y1l_next[18:0] = {1'b0, y1l[18:1]};
            else        assign y1l_next[19*j +: 19] = {y1l[19*(j-1)], y1l[19*j+1 +: 18]};
        end
        for (j = 0; j < 10; j = j + 1) begin : g_y0s
            if (j == 0) assign y0l_next[18:0] = {1'b0, y0l[18:1]};
            else        assign y0l_next[19*j +: 19] = {y0l[19*(j-1)], y0l[19*j+1 +: 18]};
        end
        // x[0] is not here: it is the sample that has not arrived
        assign xb[0] = 1'b0;
        for (j = 1; j < 20; j = j + 1) begin : g_xb
            assign xb[j] = xl[16*(j-1)] & xv[j-1];
        end
    endgenerate
    wire [10:0] pa, pb;
    generate for (j = 0; j < 10; j = j + 1) begin : g_pair
        assign pa[j] = !ext && ((xsel ? xb[j]    : yb[j])    ^ sgn);
        assign pb[j] = !ext && ((xsel ? xb[19-j] : yb[19-j]) ^ sgn);
    end endgenerate
    assign pa[10] = !ext && !xsel && ((y0l[171] & y0v[9]) ^ sgn);
    assign pb[10] = !ext && !xsel && sgn;               // a zero in offset binary
    wire [10:0] ps = pa ^ pb ^ cy;
    wire [10:0] pc = (pa & pb) | (cy & (pa ^ pb));
    // the carry-only cycle carries weight (carry - 1): the two offsets removed
    wire [10:0] adr = ext ? ~cy : ps;

    // Q2.30 coefficients: taps 2j+1 of ../rate_conv_2x.v, j = 0 (outermost) .. 9
    function signed [31:0] coef(input sel, input integer idx);
        case ({sel, idx[3:0]})
            5'h10: coef = -32'sd182065;    5'h00: coef = -32'sd91033;
            5'h11: coef =  32'sd962005;    5'h01: coef =  32'sd481002;
            5'h12: coef = -32'sd3074783;   5'h02: coef = -32'sd1537392;
            5'h13: coef =  32'sd7694273;   5'h03: coef =  32'sd3847137;
            5'h14: coef = -32'sd16531210;  5'h04: coef = -32'sd8265605;
            5'h15: coef =  32'sd32095921;  5'h05: coef =  32'sd16047961;
            5'h16: coef = -32'sd58630960;  5'h06: coef = -32'sd29315480;
            5'h17: coef =  32'sd105792982; 5'h07: coef =  32'sd52896491;
            5'h18: coef = -32'sd207949058; 5'h08: coef = -32'sd103974529;
            5'h19: coef =  32'sd676691760; 5'h09: coef =  32'sd338345880;
            5'h0A: coef =  32'sd536872959;                 // the decimator's centre tap, 20
            default: coef = 32'sd0;
        endcase
    endfunction
    reg signed [26:0] tlo [0:63];                       // {sel, pairs 4..0}
    reg signed [32:0] thi [0:127];                      // {sel, centre, pairs 9..5}
    integer m, b;
    reg signed [32:0] ts;
    initial begin
        for (m = 0; m < 64; m = m + 1) begin
            ts = 0;
            for (b = 0; b < 5; b = b + 1) if (m[b]) ts = ts + coef(m[5], b);
            tlo[m] = ts[26:0];
        end
        for (m = 0; m < 128; m = m + 1) begin
            ts = 0;
            for (b = 0; b < 6; b = b + 1) if (m[b]) ts = ts + coef(m[6], 5 + b);
            thi[m] = ts;
        end
    end
    wire signed [32:0] f  = $signed(tlo[{xsel, adr[4:0]}]) + thi[{xsel, adr[10:5]}];
`ifdef INJECT_BUG_RATE_CONV_2X_SIGN
    wire signed [33:0] as = a + f;
`else
    wire signed [33:0] as = ext ? a - f : a + f;
`endif

    // ---- outputs --------------------------------------------------------------------------
    // y: 2^29 went in at the start and 20 of the 30 places went in the pass
    wire signed [23:0] yr = as >>> 11;
    wire signed [18:0] ys = (yr > 24'sd262143) ? 19'sd262143 : (yr < -24'sd262144) ? -19'sd262144 : yr[18:0];

    // x_odd = ({a, lo} + x_in * h1) >> 30, h1 = -182065 = -(2^17 + 2^16 - 2^14 + 2^11 - 2^8 + 2^6 - 2^4 + 1)
    wire signed [34:0] xs = {{19{x_in[15]}}, x_in};
    wire signed [34:0] xh = (xs <<< 17) + (xs <<< 16) - (xs <<< 14) + (xs <<< 11)
                          - (xs <<< 8) + (xs <<< 6) - (xs <<< 4) + xs;
`ifdef INJECT_BUG_RATE_CONV_2X_NEWEST
    wire signed [49:0] xo = $signed({a, lo});
`else
    wire signed [49:0] xo = $signed({a, lo}) - $signed({{15{xh[34]}}, xh});
`endif
    wire signed [19:0] xor_ = xo >>> 30;
    // x_even = (x[10] * (2^30 + 4093) + 2^29) >> 30 = x[10]: |x[10] * 4093| < 2^29
    // between passes word j holds x[j] of the frame about to start
    wire signed [15:0] xe = xl[175:160] & {16{xv[10]}};
`ifdef INJECT_BUG_RATE_CONV_2X_CLAMP
    assign x_odd = (xor_ > 20'sd32767) ? 17'sd32767 : (xor_ < -20'sd32768) ? -17'sd32768 : xor_[16:0];
`else
    assign x_odd = (xor_ > 20'sd65535) ? 17'sd65535 : (xor_ < -20'sd65536) ? -17'sd65536 : xor_[16:0];
`endif
    assign x_even = {xe[15], xe};

    always @(posedge clk) begin
        if (!rst_n) begin
            run <= 1'b0; xsel <= 1'b0; bitn <= 5'd0; cy <= 11'd0;
            a <= 33'sd4096; lo <= 17'd0;                // 2^29 with nothing in the line
            y_out <= 19'sd0; xv <= 19'd0; y1v <= 20'd0; y0v <= 10'd0;
        end else begin
            if (decim_valid) begin
                run <= 1'b1; xsel <= 1'b0; bitn <= 5'd0; cy <= 11'd0; a <= 33'sd536870912;
                y1v[0] <= 1'b1; y0v[0] <= 1'b1;
            end else if (run) begin
                a <= as >>> 1; lo <= {as[0], lo[16:1]}; cy <= pc; bitn <= bitn + 5'd1;
                if (ext) begin
                    bitn <= 5'd0; cy <= 11'd0;
                    if (!xsel) begin
                        y_out <= ys; xsel <= 1'b1; a <= 33'sd536870912;
                        y1v <= {y1v[18:0], 1'b0}; y0v <= {y0v[8:0], 1'b0};
                    end else begin
                        run <= 1'b0; xsel <= 1'b0; xv <= {xv[17:0], 1'b0};
                    end
                end
            end
            if (interp_valid) xv[0] <= 1'b1;
        end
        // the lines: word 0 is loaded in parallel, everything else only shifts
        if (interp_valid) xl[15:0] <= x_in;
        else if (shift && xsel) xl <= xl_next;
        if (decim_valid) begin y1l[18:0] <= y_odd; y0l[18:0] <= y_even; end
        else if (shift && !xsel) begin y1l <= y1l_next; y0l <= y0l_next; end
    end

`ifndef SYNTHESIS
    always @(posedge clk) if (rst_n && run && (interp_valid || decim_valid)) begin
        $display("rate_conv_2x: WINDOW VIOLATION -- a strobe arrived %0d cycles into the serial pass", bitn);
        $fatal(1);
    end
`endif
endmodule
`default_nettype wire
