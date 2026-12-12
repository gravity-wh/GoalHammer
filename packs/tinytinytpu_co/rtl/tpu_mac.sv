module tpu_mac (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [7:0]  a,
    input  logic [7:0]  b,
    input  logic [15:0] acc_in,
    output logic [15:0] acc_out
);
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)
            acc_out <= 16'd0;
        else
            acc_out <= acc_in + (a * b);
    end
endmodule
