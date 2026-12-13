module COUNT4(input CLK, RESET, output reg [3:0] Q);
always @(posedge CLK) if (RESET) Q <= 0; else Q <= {Q[3:0]} + 1'b1;
endmodule
