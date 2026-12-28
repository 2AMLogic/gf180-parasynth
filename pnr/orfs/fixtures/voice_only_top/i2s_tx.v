module i2s_tx(input wire clk, input wire [7:0] sample, output wire bclk, output wire lrclk, output wire sdata);
    assign bclk = clk; assign lrclk = sample[0]; assign sdata = sample[7];
endmodule
