// The serial rate converter, strobed as voice_dp.v strobes it: interp_valid,
// then decim_valid, once per frame (tools/verify_voice_shared.py conv). The gap
// from decim_valid to the next interp_valid varies from 38, the shortest the
// contract allows, upwards. A second reset part-way through must clear the
// filter: the model is restarted there by replaying the vectors from row 0.
`timescale 1ns/1ps
`default_nettype none
module tb_rate_conv_2x_framed;
    reg clk = 1'b0; always #5 clk = ~clk;
    reg rst_n = 1'b0, interp_valid = 1'b0, decim_valid = 1'b0;
    reg signed [15:0] x_in = 0; reg signed [18:0] y_even = 0, y_odd = 0;
    wire signed [16:0] x_even, x_odd; wire signed [18:0] y_out;
    rate_conv_2x dut(.*);
    integer fd, rc, frames, bad = 0, xv, e0, e1, i0, i1, ey, pass;
    reg [1023:0] path;
    initial begin
        if (!$value$plusargs("vectors=%s", path)) $fatal(2);
        for (pass = 0; pass < 2; pass = pass + 1) begin
            fd = $fopen(path, "r"); if (!fd) $fatal(2);
            // the second pass resets in the middle of a serial pass
            @(negedge clk); rst_n = 1'b0; @(negedge clk); rst_n = 1'b1;
            frames = 0;
            while (!$feof(fd) && (pass == 1 || frames < 211)) begin
                rc = $fscanf(fd, "%d %d %d %d %d %d\n", xv, e0, e1, i0, i1, ey);
                if (rc != 6) $fatal(2);
                @(negedge clk); x_in = xv; interp_valid = 1'b1; #1;
                if (x_even !== e0[16:0] || x_odd !== e1[16:0]) begin
                    if (bad < 8) $display("pass %0d frame %0d: x %0d,%0d want %0d,%0d", pass, frames, x_even, x_odd, e0, e1);
                    bad = bad + 1;
                end
                @(negedge clk); interp_valid = 1'b0; x_in = 16'hxxxx;
                repeat (frames % 7) @(negedge clk);
                y_even = i0; y_odd = i1; decim_valid = 1'b1; #1;
                if (y_out !== ey[18:0]) begin
                    if (bad < 8) $display("pass %0d frame %0d: y %0d want %0d", pass, frames, y_out, ey);
                    bad = bad + 1;
                end
                @(negedge clk); decim_valid = 1'b0; y_even = 19'hxxxxx; y_odd = 19'hxxxxx;
                frames = frames + 1;
                if (pass == 1 || frames < 211) repeat (37 + frames % 5 - 1) @(negedge clk);
                else repeat (9) @(negedge clk);
            end
            $fclose(fd);
        end
        if (bad) $display("FRAMED_FAIL frames=%0d mismatches=%0d", frames, bad);
        else $display("FRAMED_PASS frames=%0d", frames);
        $finish;
    end
endmodule
`default_nettype wire
