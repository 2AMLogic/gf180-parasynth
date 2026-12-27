module spi_ctl(input wire clk, input wire sck, input wire mosi, input wire cs_n, output wire miso);
    assign miso = mosi & ~cs_n;
endmodule
