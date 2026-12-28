module ladder_dp_n #(parameter NCH = 2)(input wire clk, input wire [7:0] x, output wire [7:0] y);
    assign y = x ^ {NCH{x[0]}};
endmodule
