module COUNT4(input CLK, RESET, output reg [3:0] Q);
always @(posedge CLK) if (RESET) Q <= 4'b0000; else Q <= Q + 4'd1;
endmodule
