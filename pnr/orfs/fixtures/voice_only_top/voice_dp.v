module voice_dp(input wire clk, input wire [7:0] dmix, input wire [7:0] body, input wire done, output wire [7:0] sample);
    wire [7:0] y;
    ladder_dp_n #(.NCH(2)) u_ladder (.clk(clk), .x(dmix + body), .y(y));
    assign sample = done ? y : 8'h00;
endmodule
