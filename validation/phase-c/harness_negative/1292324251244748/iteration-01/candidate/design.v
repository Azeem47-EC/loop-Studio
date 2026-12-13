module RIPPLE4(input [3:0] A,B, output [4:0] Y);
wire [4:0] c; assign c[0]=1'b0; genvar i;
generate for (i=0;i<4;i=i+1) begin: bit_slice
assign Y[i] = A[i] ^ B[i] ^ c[i];
assign c[i+1] = (A[i] & B[i]) | (A[i] & c[i]) | (B[i] & c[i]);
end endgenerate
assign Y[4]=c[4]; endmodule
