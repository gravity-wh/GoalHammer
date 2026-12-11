`timescale 1ns/1ps
module tb_counter;
    reg clk = 0;
    reg rst_n = 0;
    reg en = 0;
    wire [7:0] q;

    always #5 clk = ~clk;

    counter dut (.clk(clk), .rst_n(rst_n), .en(en), .q(q));

    integer i;
    integer errors = 0;

    initial begin
        // Start FSDB recording.  Wrapped in `ifdef so the same bench also
        // compiles without the Verdi PLI tab.
`ifdef FSDB_DUMP
        $fsdbDumpfile("tb_counter.fsdb");
        $fsdbDumpvars(0, tb_counter);
`endif
        // Hold reset for two full cycles; en stays 0 until reset is released.
        repeat (2) @(posedge clk);
        #1 rst_n = 1;
        #1 en = 1;
        // Sample just before each rising edge: q holds the value from the
        // previous edge, so the first sample after reset is 0.
        for (i = 0; i < 16; i = i + 1) begin
            @(negedge clk);
            #1;
            if (q !== i[7:0]) begin
                $display("FAIL: cycle %0d got %0d expected %0d", i, q, i);
                errors = errors + 1;
            end else begin
                $display("PASS: cycle %0d q=%0d", i, q);
            end
        end
        if (errors == 0) $display("TEST_PASS");
        else $display("TEST_FAIL errors=%0d", errors);
        $finish;
    end
endmodule
