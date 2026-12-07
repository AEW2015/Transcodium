`timescale 1ns/1ps
module hawkeye_jtag_mailbox_tb;
    logic tck = 0, clk = 0, reset_n = 0;
    logic tdi = 0, capture_dr = 0, shift_dr = 0, update_dr = 0, mailbox_selected = 0;
    logic tdo;
    always #4 clk = !clk;

    logic [1:0] valid_req, ready_req, valid_rsp, ready_rsp;
    logic [1:0][40:0] source_req;
    logic [1:0][32:0] source_rsp;
    logic pcie_valid = 0, pcie_response_ready = 0;
    logic [40:0] pcie_request = '0;
    assign valid_req[0] = pcie_valid;
    assign ready_rsp[0] = pcie_response_ready;
    assign source_req[0] = pcie_request;
    logic request_valid, request_ready, response_valid, response_ready;
    logic [40:0] request;
    logic [32:0] response;
    logic accept_requests = 1, allow_response = 1, pending;
    logic [40:0] saved;
    int count = 0;

    hawkeye_jtag_mailbox_scan scan (
        .control_clk(clk), .reset_n, .tck, .tdi, .tdo, .capture_dr, .shift_dr, .update_dr, .mailbox_selected,
        .request_valid(valid_req[1]), .request_ready(ready_req[1]), .request_write(source_req[1][40]),
        .request_address(source_req[1][39:32]), .request_data(source_req[1][31:0]),
        .response_valid(valid_rsp[1]), .response_ready(ready_rsp[1]), .response_error(source_rsp[1][32]),
        .response_data(source_rsp[1][31:0])
    );
    hawkeye_mailbox_arbiter arbiter (
        .clk, .reset_n, .source_request_valid(valid_req), .source_request_ready(ready_req), .source_request(source_req),
        .source_response_valid(valid_rsp), .source_response_ready(ready_rsp), .source_response(source_rsp),
        .request_valid, .request_ready, .request, .response_valid, .response_ready, .response
    );

    assign request_ready = accept_requests && !pending;
    assign response_valid = pending && allow_response;
    assign response = {saved[39:32] == 8'hfe, saved[31:0] ^ 32'h12345678};
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            pending <= 0;
            saved <= '0;
            count <= 0;
        end else if (request_valid && request_ready) begin
            pending <= 1;
            saved <= request;
            count <= count + 1;
        end else if (response_valid && response_ready) begin
            pending <= 0;
        end
    end

    task automatic pulse;
        #6 tck = 1;
        #7 tck = 0;
        #1;
    endtask

    task automatic transact(input logic [63:0] incoming, output logic [63:0] outgoing,
                            input logic allow_after_capture = 0);
        capture_dr = 1;
        pulse();
        capture_dr = 0;
        if (allow_after_capture) allow_response = 1;
        shift_dr = 1;
        for (int j = 0; j < 64; j++) begin
            outgoing[j] = tdo;
            tdi = incoming[j];
            pulse();
        end
        shift_dr = 0;
        update_dr = 1;
        pulse();
        update_dr = 0;
    endtask

    logic [63:0] word;
    initial begin
        repeat (4) pulse();
        reset_n = 1;
        repeat (4) pulse();
        transact(64'h8000000000000000, word);
        if (word != 64'h484a4d31 || count != 0) $fatal(1, "signature scan submitted a request");

        mailbox_selected = 1;
        allow_response = 0;
        transact(64'h8000015612340000, word);
        if (word[3:0] != 1) $fatal(1, "first transaction could not start");
        // The reply appears during Shift-DR, after Capture-DR. This scan
        // requests ACK but must not remove a reply it did not observe.
        transact(64'h4000000000000000, word, 1);
        if (word[1]) $fatal(1, "late reply appeared in an earlier Capture-DR snapshot");
        transact(64'h4000000000000000, word);
        if (word[3:0] != 2 || word[63:32] != (32'h12340000 ^ 32'h12345678) || count != 1)
            $fatal(1, "late reply was lost, duplicated or corrupted");

        // Block an accepted PCIe request and add a JTAG request while the
        // mailbox is busy. Their responses must remain independent.
        accept_requests = 0;
        @(negedge clk);
        pcie_request = 41'h110cafef00d;
        pcie_valid = 1;
        transact(64'h800001fe10203040, word);
        if (word[3:0] != 1 || request != source_req[0] || !request_valid)
            $fatal(1, "stalled PCIe request changed when the JTAG request arrived");
        accept_requests = 1;
        @(posedge clk);
        @(negedge clk);
        pcie_valid = 0;
        transact(64'h4000000000000000, word);
        if (word[1] || !valid_rsp[0] || source_rsp[0] != {1'b0, (32'hcafef00d ^ 32'h12345678)} || count != 2)
            $fatal(1, "PCIe response leaked, disappeared or changed under backpressure");
        @(negedge clk);
        pcie_response_ready = 1;
        transact(64'h4000000000000000, word);
        if (word[1]) $fatal(1, "unexpected JTAG Capture-DR before target reply");
        transact(64'h4000000000000000, word);
        if (word[3:0] != 6 || word[63:32] != (32'h10203040 ^ 32'h12345678) || count != 3)
            $fatal(1, "JTAG error response was not directed to its original source");
        transact(0, word);
        if (word[3:0] != 1) $fatal(1, "JTAG request did not return idle");
        $display("PASS JTAG request and response, late acknowledgement, and PCIe arbitration");
        $finish;
    end
endmodule
