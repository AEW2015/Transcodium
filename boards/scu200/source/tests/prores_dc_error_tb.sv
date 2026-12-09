`timescale 1ns/1ps

module prores_dc_error_tb #(parameter bit RETIME_WORD_DECODER = 0);
    logic clk = 0;
    logic reset = 1, start_valid = 0, start_ready;
    logic [2:0] log2_blocks;
    logic in_valid = 0, in_last, in_ready;
    logic [2:0] in_bytes;
    logic [31:0] in_data;
    logic coeff_valid, coeff_dc;
    logic signed [15:0] coeff_value;
    logic status_valid, status_ready = 0;
    logic [1:0] status;
    logic [9:0] dc_bits;
    int coefficients = 0;

    always #2.5 clk = !clk;
    prores_slice_entropy #(.RETIME_WORD_DECODER(RETIME_WORD_DECODER)) dut (
        .clk, .reset, .start_valid, .start_ready, .log2_blocks,
        .in_valid, .in_last, .in_bytes, .in_data, .in_ready,
        .coeff_valid, .coeff_dc, .coeff_ready(1'b1), .coeff_value,
        .coeff_block(), .coeff_scan_index(), .coeff_raster_index(), .coeff_run(),
        .status_valid, .status_ready, .status, .dc_bits
    );

    always @(posedge clk) if (coeff_valid) begin
        if (!coeff_dc || coeff_value != 0) $fatal(1, "Unexpected decoded coefficient");
        coefficients <= coefficients + 1;
    end

    task automatic start_plane(input logic [2:0] blocks);
        start_valid = 1;
        log2_blocks = blocks;
        do @(posedge clk); while (!start_ready);
        @(negedge clk);
        start_valid = 0;
    endtask

    task automatic push(input logic [31:0] bits, input logic [2:0] bytes, input logic last);
        in_data = bits;
        in_bytes = bytes;
        in_last = last;
        in_valid = 1;
        do @(posedge clk); while (!in_ready);
        @(negedge clk);
        in_valid = 0;
    endtask

    task automatic check_result(input logic [1:0] expected_status, input logic [9:0] expected_bits);
        wait (status_valid);
        @(negedge clk);
        if (status != expected_status || dc_bits != expected_bits)
            $fatal(1, "Unexpected DC result status=%0d bits=%0d", status, dc_bits);
        status_ready = 1;
        @(negedge clk);
        status_ready = 0;
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        start_plane(1);
        // The first DC consumes 30 bits and overflows. These beats also
        // make the following rice word available while the error retires.
        push(32'h000fffff, 4, 0);
        push(32'hff000000, 1, 1);
        check_result(3, 30);
        if (coefficients != 0) $fatal(1, "Malformed plane emitted a coefficient");

        start_plane(0);
        push(32'h80000000, 1, 1);
        check_result(0, 6);
        if (coefficients != 1) $fatal(1, "The following valid plane did not recover");
        $display("PRORES_DC_ERROR_PASS discarded malformed plane and recovered");
        $finish;
    end

    initial #5000 $fatal(1, "ProRes DC regression timed out");
endmodule
