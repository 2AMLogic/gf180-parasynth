module drum_regs #(parameter STOPS = 11)(input wire clk, output wire [7:0] bus);
    assign bus = {STOPS{1'b0}} >> 3;
endmodule
