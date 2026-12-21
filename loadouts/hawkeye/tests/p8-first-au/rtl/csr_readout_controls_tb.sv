`timescale 1ns/1ps
module csr_direct_control #(
    parameter int INSTANCE = 22,
    parameter int WORDS = 44,
    parameter logic [31:0] SCHEMA = 32'h48454c31
) (
    input logic clk, tck, rst,
    output logic done = 0
);
    logic tdi = 0, capture_dr = 0, shift_dr = 0, update_dr = 0, tdo;
    logic [WORDS-1:0][31:0] csr;
    int cycles = 0, accepted = 0, accepted_cycle = 0, responses = 0;
    hawkeye_ingress_trace_endpoint #(.WORDS(WORDS)) dut (
        .clk, .rst, .csr, .tck, .tdi, .tdo, .capture_dr, .shift_dr, .update_dr, .ir(2'd1)
    );

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!rst && dut.request_valid && dut.request_ready) begin
            accepted <= accepted + 1;
            accepted_cycle <= cycles;
        end
        if (!rst && dut.response_valid && dut.response_ready) begin
            if (cycles - accepted_cycle != 1) $fatal(1, "control latency changed for instance %d", INSTANCE);
            responses <= responses + 1;
        end
    end

    task automatic exchange(input logic [63:0] next_word, output logic [63:0] observed);
        @(negedge tck);
        capture_dr = 1;
        @(negedge tck);
        capture_dr = 0;
        shift_dr = 1;
        for (int bit_index = 0; bit_index < 64; ++bit_index) begin
            observed[bit_index] = tdo;
            tdi = next_word[bit_index];
            @(negedge tck);
        end
        shift_dr = 0;
        update_dr = 1;
        @(negedge tck);
        update_dr = 0;
    endtask

    task automatic check_read(input logic [7:0] address, input logic [31:0] data, input bit error_expected);
        logic [63:0] scan_word;
        exchange({1'b1, 23'd0, address, 32'd0}, scan_word);
        if (scan_word[3:0] !== 4'h1) $fatal(1, "control ready register changed");
        exchange(64'd0, scan_word);
        if (!scan_word[1]) exchange(64'd0, scan_word);
        if (scan_word[63:32] !== data || scan_word[3:0] !== {1'b0, error_expected, 1'b1, 1'b0})
            $fatal(1, "instance %d address %h response %h expected %h", INSTANCE, address, scan_word, data);
        exchange(64'h4000000000000000, scan_word);
        if (scan_word[63:32] !== data || !scan_word[1]) $fatal(1, "control ack condition changed");
        $display("CONTROL_READ instance=%0d address=%02x data=%08x error=%0d", INSTANCE, address, data, error_expected);
    endtask

    initial begin
        for (int i = 0; i < WORDS; ++i) csr[i] = 32'habc1_02ff ^ (32'(i) * 32'h9e37_79b9);
        csr[0] = SCHEMA;
        wait (!rst);
        repeat (5) @(negedge tck);
        for (int i = WORDS - 1; i >= 0; --i) check_read(8'(i), csr[i], 0);
        check_read(8'(WORDS), 32'd0, 1);
        check_read(0, SCHEMA, 0);
        if (accepted != WORDS + 2 || responses != accepted) $fatal(1, "control count changed");
        $display("CONTROL_PASS instance=%0d replies=%0d latency=1", INSTANCE, responses);
        done = 1;
    end
endmodule

module csr_readout_controls_tb;
    logic clk = 0, tck = 0, rst = 1;
    always #4 clk = ~clk;
    always #16.667 tck = ~tck;
    wire read_done, tag_done;
    csr_direct_control #(.INSTANCE(22), .WORDS(44), .SCHEMA(32'h48454c31)) reads (.clk, .tck, .rst, .done(read_done));
    csr_direct_control #(.INSTANCE(23), .WORDS(8), .SCHEMA(32'h50385431)) tag (.clk, .tck, .rst, .done(tag_done));
    initial begin
        repeat (5) @(negedge tck);
        rst = 0;
        wait (read_done && tag_done);
        $finish;
    end
    initial begin
        #1000000;
        $fatal(1, "control mailbox regression timed out");
    end
endmodule
