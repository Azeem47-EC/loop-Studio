module MATMUL_2X2_ROW(
  input  [1:0] A,
  input  [1:0] W,
  input  [3:0] PIN,
  output [3:0] POUT
);
  PE_FMA_CELL_X1_5 u00(.A(A[0]), .W(W[0]), .PIN(PIN[0]), .Y(POUT[0]));
  PE_FMA_CELL_X1_5 u01(.A(A[0]), .W(W[1]), .PIN(PIN[1]), .Y(POUT[1]));
  PE_FMA_CELL_X1_5 u10(.A(A[1]), .W(W[0]), .PIN(PIN[2]), .Y(POUT[2]));
  PE_FMA_CELL_X1_5 u11(.A(A[1]), .W(W[1]), .PIN(PIN[3]), .Y(POUT[3]));
endmodule
