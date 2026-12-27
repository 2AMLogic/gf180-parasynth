module drum_kit #(parameter STOPS = 11)(input wire clk, input wire [7:0] bus, output wire [7:0] mix_out, output wire [7:0] body_out);
    assign mix_out = bus; assign body_out = bus;
endmodule
