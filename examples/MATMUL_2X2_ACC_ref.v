module MATMUL_2X2_ACC(
  input            CLK,
  input            RESET,
  input            ACC_EN,
  input      [1:0] A00, A01, A10, A11,
  input      [1:0] B00, B01, B10, B11,
  output reg [4:0] C00, C01, C10, C11
);
  wire [4:0] p00 = {1'b0, (A00 * B00)} + {1'b0, (A01 * B10)};
  wire [4:0] p01 = {1'b0, (A00 * B01)} + {1'b0, (A01 * B11)};
  wire [4:0] p10 = {1'b0, (A10 * B00)} + {1'b0, (A11 * B10)};
  wire [4:0] p11 = {1'b0, (A10 * B01)} + {1'b0, (A11 * B11)};
  always @(posedge CLK) begin
    if (RESET) begin
      C00 <= 5'd0;
      C01 <= 5'd0;
      C10 <= 5'd0;
      C11 <= 5'd0;
    end else if (ACC_EN) begin
      C00 <= C00 + p00;
      C01 <= C01 + p01;
      C10 <= C10 + p10;
      C11 <= C11 + p11;
    end else begin
      C00 <= p00;
      C01 <= p01;
      C10 <= p10;
      C11 <= p11;
    end
  end
endmodule
