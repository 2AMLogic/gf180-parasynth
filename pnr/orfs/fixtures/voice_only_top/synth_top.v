// A six-module stand-in for rtl-sketch/synth_top.v's drum selection (issue #1049): the
// same WITH_DRUMS generate, the same block names, nothing else. It exists so that
// voice_only_fit.py's hierarchy control can be tested in under a second.
`default_nettype none
module synth_top #(parameter WITH_DRUMS = 1, parameter STOPS = 11)(input wire clk, output wire [7:0] sample, output wire done);
    wire [7:0] dbus, mix, body;
    generate if (WITH_DRUMS) begin : g_drums
        drum_regs #(.STOPS(STOPS)) u_dregs (.clk(clk), .bus(dbus));
        drum_kit #(.STOPS(STOPS)) u_drums (.clk(clk), .bus(dbus), .mix_out(mix), .body_out(body));
        assign done = 1'b0;
    end else begin : g_no_drums
        assign mix = 8'h00;
        assign body = 8'h00;
        assign done = 1'b1;
    end endgenerate
    wire sck, mosi, cs_n, miso, bclk, lrclk, sdata;
    spi_ctl u_spi (.clk(clk), .sck(sck), .mosi(mosi), .cs_n(cs_n), .miso(miso));
    voice_dp u_voice (.clk(clk), .dmix(mix), .body(body), .done(done), .sample(sample));
    i2s_tx u_i2s (.clk(clk), .sample(sample), .bclk(bclk), .lrclk(lrclk), .sdata(sdata));
endmodule
`default_nettype wire
