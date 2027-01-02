// decim_out_2x.v -- the direct 2x voice's one rate converter (issue #1048).
//
// The decimator half of rate_conv_2x.v: 96 kHz ladder output to 48 kHz, the
// same 41 taps, Q2.30 coefficients, rounding and clamp, so its model is
// CausalRateConverter.decimate (model/filter_rate_chain.py). Bit-serial
// distributed arithmetic as in voice_shared/rate_conv_2x.v, whose header
// explains it: 19 shifts present every sample's bits at fixed taps and advance
// the line by one sample; the 20th cycle takes the carries and the sign offset.
//
// y_out is ready when decim_valid is high: taps 0 and 40 are zero, so the newest
// pair does not reach this frame's sample, which was computed after the previous
// strobe. decim_valid must not come within 20 cycles of the last (checked below).
// Each sample has a VALID bit; reset clears those and not the samples.
// Negative control: INJECT_BUG_DECIM_OUT_SIGN (the offset is never taken out).
`default_nettype none
module decim_out_2x (
    input wire clk, input wire rst_n,
    input wire decim_valid, input wire signed [18:0] y_even, y_odd,
    output reg signed [18:0] y_out
);
    reg [379:0] y1l; reg [19:0] y1v;                   // y_odd history, newest first
    reg [189:0] y0l; reg [9:0]  y0v;                   // y_even history
    reg        run;
    reg [4:0]  bitn;
    reg [10:0] cy;
    reg signed [31:0] a;
    wire ext   = bitn == 5'd19;                        // the carry-only cycle
    wire sgn   = bitn == 5'd18;                        // the sign bits are on the taps
    wire [19:0] yb;
    wire [379:0] y1l_next; wire [189:0] y0l_next;
    wire [10:0] pa, pb;
    genvar j;
    generate
        for (j = 0; j < 20; j = j + 1) begin : g_y1
            assign yb[j] = y1l[19*j] & y1v[j];
            if (j == 0) assign y1l_next[18:0] = {1'b0, y1l[18:1]};
            else        assign y1l_next[19*j +: 19] = {y1l[19*(j-1)], y1l[19*j+1 +: 18]};
        end
        for (j = 0; j < 10; j = j + 1) begin : g_y0
            if (j == 0) assign y0l_next[18:0] = {1'b0, y0l[18:1]};
            else        assign y0l_next[19*j +: 19] = {y0l[19*(j-1)], y0l[19*j+1 +: 18]};
            assign pa[j] = !ext && (yb[j]    ^ sgn);
            assign pb[j] = !ext && (yb[19-j] ^ sgn);
        end
    endgenerate
    assign pa[10] = !ext && ((y0l[171] & y0v[9]) ^ sgn);
    assign pb[10] = !ext && sgn;
    wire [10:0] adr = ext ? ~cy : pa ^ pb ^ cy;

    function signed [31:0] coef(input integer idx);
        case (idx)
            0: coef = -32'sd91033;      1: coef =  32'sd481002;
            2: coef = -32'sd1537392;    3: coef =  32'sd3847137;
            4: coef = -32'sd8265605;    5: coef =  32'sd16047961;
            6: coef = -32'sd29315480;   7: coef =  32'sd52896491;
            8: coef = -32'sd103974529;  9: coef =  32'sd338345880;
            default: coef = 32'sd536872959;            // the centre tap, 20
        endcase
    endfunction
    reg signed [25:0] tlo [0:31];                       // pairs 4..0
    reg signed [31:0] thi [0:63];                       // centre, pairs 9..5
    integer m, b;
    reg signed [31:0] ts;
    initial begin
        for (m = 0; m < 32; m = m + 1) begin
            ts = 0; for (b = 0; b < 5; b = b + 1) if (m[b]) ts = ts + coef(b);
            tlo[m] = ts[25:0];
        end
        for (m = 0; m < 64; m = m + 1) begin
            ts = 0; for (b = 0; b < 6; b = b + 1) if (m[b]) ts = ts + coef(5 + b);
            thi[m] = ts;
        end
    end
    wire signed [32:0] f  = $signed(tlo[adr[4:0]]) + thi[adr[10:5]];
`ifdef INJECT_BUG_DECIM_OUT_SIGN
    wire signed [33:0] as = a + f;
`else
    wire signed [33:0] as = ext ? a - f : a + f;
`endif
    wire signed [22:0] yr = as >>> 11;
    always @(posedge clk) begin
        if (!rst_n) begin
            run <= 1'b0; bitn <= 5'd0; cy <= 11'd0; a <= 32'sd0;
            y_out <= 19'sd0; y1v <= 20'd0; y0v <= 10'd0;
        end else if (decim_valid) begin
            run <= 1'b1; bitn <= 5'd0; cy <= 11'd0; a <= 32'sd536870912;
            y1v[0] <= 1'b1; y0v[0] <= 1'b1;
        end else if (run) begin
            a <= as >>> 1; cy <= (pa & pb) | (cy & (pa ^ pb)); bitn <= bitn + 5'd1;
            if (ext) begin
                run <= 1'b0;
                y_out <= (yr > 23'sd262143) ? 19'sd262143 : (yr < -23'sd262144) ? -19'sd262144 : yr[18:0];
                y1v <= {y1v[18:0], 1'b0}; y0v <= {y0v[8:0], 1'b0};
            end
        end
        if (decim_valid) begin y1l[18:0] <= y_odd; y0l[18:0] <= y_even; end
        else if (run && !ext) begin y1l <= y1l_next; y0l <= y0l_next; end
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (rst_n && run && decim_valid) begin
        $display("decim_out_2x: WINDOW VIOLATION -- a strobe %0d cycles into the serial pass", bitn);
        $fatal(1);
    end
    always @(posedge clk) if (rst_n && run && (as > 34'sd4294967295 || as < -34'sd4294967296)) begin
        $display("decim_out_2x: the running sum left its register"); $fatal(1);
    end
`endif
endmodule
`default_nettype wire
