`timescale 1ns/1ps
module csr_held_readout_tb;
    localparam bit PIPELINE_READOUT = 1;
    logic clk = 0, tck = 0, rst = 1;
    always #2.5 clk = ~clk;
    always #16.667 tck = ~tck;
    logic tdi = 0, capture_dr = 0, shift_dr = 0, update_dr = 0;
    logic tdo;
    logic [49:0][31:0] csr;
    int cycle = 0, accepted, responded, endpoint_cycle;
    int launch_cycle, captured, canceled;
    logic [32:0] last_payload, older_payload;
    wire [32:0] held_payload = {dut.pipelined_readout.held_response_error,
                               dut.pipelined_readout.held_response_data};

    hawkeye_ingress_trace_endpoint #(.WORDS(50), .PIPELINE_READOUT(PIPELINE_READOUT)) dut (
        .clk, .rst, .csr, .tck, .tdi, .tdo, .capture_dr, .shift_dr, .update_dr, .ir(2'd1)
    );

    always @(posedge clk) begin
        cycle <= cycle + 1;
        last_payload <= held_payload;
        older_payload <= last_payload;
        if (!rst) begin
            if (dut.pipelined_readout.bank_pending) launch_cycle <= cycle;
            if (dut.pipelined_readout.stable_delay[2]) begin
                if (cycle - launch_cycle != 3 || held_payload !== last_payload || held_payload !== older_payload)
                    $fatal(1, "stored CSR word changed between launch and its three-cycle capture");
                captured <= captured + 1;
            end
            if (dut.request_valid && dut.request_ready) begin
                accepted <= accepted + 1;
                endpoint_cycle <= cycle;
                if (!dut.request_write && dut.request_address == 16)
                    csr[16] <= 32'h3b02_9055;
            end
            if (dut.response_valid && dut.response_ready) begin
                responded <= responded + 1;
                if (cycle - endpoint_cycle != 5)
                    $fatal(1, "unexpected target response latency");
            end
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

    task automatic transact(input logic [7:0] address, input logic write_request,
                            input logic [31:0] expected, input logic error_expected);
        logic [63:0] response, request;
        request = {1'b1, 22'd0, write_request, address, 32'h1234_abcd};
        exchange(request, response);
        if (response[3:0] != 4'h1) $fatal(1, "mailbox did not accept ready request");
        exchange(64'd0, response);
        if (!response[1]) exchange(64'd0, response);
        if (response[63:32] !== expected || response[3:0] !== {1'b0, error_expected, 1'b1, 1'b0})
            $fatal(1, "CSR %02x write=%0d response=%016x expected=%08x error=%0d",
                   address, write_request, response, expected, error_expected);
        exchange(64'h4000000000000000, response);
        if (response[63:32] !== expected || !response[1]) $fatal(1, "response changed before acknowledge");
        $display("CSR_READ address=%02x write=%0d data=%08x error=%0d", address, write_request, expected, error_expected);
    endtask

    task automatic reset_pending();
        logic [63:0] response;
        fork
            begin
                exchange(64'h8000000000000000, response);
            end
            begin
                wait (dut.pipelined_readout.stable_delay[0]);
                @(negedge clk);
                rst = 1;
                repeat (5) @(negedge tck);
                rst = 0;
            end
        join
        repeat (5) @(negedge tck);
        exchange(64'd0, response);
        if (response !== 64'd1) $fatal(1, "reset leaked an in-flight stale CSR reply");
        canceled++;
        $display("CSR_HELD_RESET_PASS canceled=%0d", canceled);
    endtask

    initial begin
        for (int word_index = 0; word_index < 50; word_index++)
            csr[word_index] = 32'h96a3_04d2 ^ (32'h9e37_79b9 * 32'(word_index));
        csr[0] = 32'h48454c31;
        csr[16] = 32'ha5ef_dbe0;
        csr[40] = 32'h50385331;
        csr[42] = 32'd1945;
        csr[44] = 32'h50384631;
        csr[45] = 0;
        repeat (5) @(negedge tck);
        rst = 0;
        repeat (5) @(negedge tck);
        transact(0, 0, 32'h48454c31, 0);
        transact(42, 0, 32'd1945, 0);
        transact(40, 0, 32'h50385331, 0);
        transact(44, 0, 32'h50384631, 0);
        transact(45, 0, 32'd0, 0);
        transact(16, 0, 32'ha5ef_dbe0, 0);
        transact(16, 0, 32'h3b02_9055, 0);
        for (int word_index = 49; word_index >= 0; word_index--)
            transact(8'(word_index), 0, csr[word_index], 0);
        transact(50, 0, 32'd0, 1);
        transact(255, 0, 32'd0, 1);
        transact(42, 1, 32'd0, 1);
        reset_pending();
        transact(42, 0, 32'd1945, 0);
        if (accepted != 62 || responded != 61 || captured != 61 || canceled != 1)
            $fatal(1, "request and response counts differ accepted=%0d responded=%0d received=%0d canceled=%0d",
                   accepted, responded, captured, canceled);
        $display("CSR_READOUT_PASS addresses=%0d target_latency=5 stable_edges=3", responded);
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1, "mailbox CSR readback timed out");
    end
endmodule
