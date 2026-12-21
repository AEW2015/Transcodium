`timescale 1ns/1ps
module burst_tail_case #(parameter bit BURST = 0) (output logic passed = 0);
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0;
    always #2 clk = !clk;
    logic link_up = 1, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h0200;
    logic cmd_valid = 0, lease_granted = 1, lease_bank = 0, lease_slot = 0;
    logic [31:0] lease_length = 0;
    logic [63:0] cmd_host_base = 64'h100001000;
    logic [31:0] cmd_host_span = 0, cmd_marker = 32'h8ad0b9f3;
    logic tx_issue, done_ready = 0;
    logic [1:0] tx_empty[2];
    logic [255:0] tx_tlp[2];
    logic [1:0] cmd_ready, lease_held, mem_bank, tx_valid, tx_offer, tx_sop, tx_eop, done_valid, quarantine;
    logic [2:0] status[2];
    mem_request_t request[2];
    mem_response_t mem_response;
    int cycles = 0, remain = 0, read_index = 0, headers = 0;
    bit malformed = 0;

    hawkeye_c2h_control #(.READ_BURST(BURST), .WATCHDOG_LIMIT(128)) control (
        .cmd_ready(cmd_ready[0]), .lease_held(lease_held[0]), .mem_bank(mem_bank[0]), .mem_request(request[0]),
        .tx_valid(tx_valid[0]), .tx_offer(tx_offer[0]), .tx_sop(tx_sop[0]), .tx_eop(tx_eop[0]),
        .tx_empty(tx_empty[0]), .tx_tlp(tx_tlp[0]), .done_valid(done_valid[0]),
        .quarantine(quarantine[0]), .status(status[0]), .*
    );
    hawkeye_dma_c2h #(.READ_BURST(BURST), .WATCHDOG_LIMIT(128)) candidate (
        .cmd_ready(cmd_ready[1]), .lease_held(lease_held[1]), .mem_bank(mem_bank[1]), .mem_request(request[1]),
        .tx_valid(tx_valid[1]), .tx_offer(tx_offer[1]), .tx_sop(tx_sop[1]), .tx_eop(tx_eop[1]),
        .tx_empty(tx_empty[1]), .tx_tlp(tx_tlp[1]), .done_valid(done_valid[1]),
        .quarantine(quarantine[1]), .status(status[1]), .*
    );

    assign tx_issue = tx_valid[0] && cycles % 9 >= 2;
    always_comb begin
        mem_response = '0;
        mem_response.arready = remain == 0 && cycles % 7 >= 2;
        mem_response.rvalid = remain != 0 && cycles % 11 >= 3;
        mem_response.rid = 7'h7d;
        mem_response.rlast = remain == 1;
        if (malformed) mem_response.rresp = 2;
        for (int lane = 0; lane < 32; lane++)
            mem_response.rdata[8*lane +: 8] = 8'(read_index * 53 + lane * 17 + int'(lease_length));
    end

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!reset_n || (cmd_valid && cmd_ready[0])) begin
            remain <= 0;
            read_index <= 0;
            headers <= 0;
        end else if (reset_n) begin
            if (request[0] !== request[1] || cmd_ready[0] !== cmd_ready[1] || lease_held[0] !== lease_held[1] ||
                mem_bank[0] !== mem_bank[1] || tx_valid[0] !== tx_valid[1] || tx_offer[0] !== tx_offer[1] ||
                tx_sop[0] !== tx_sop[1] || tx_eop[0] !== tx_eop[1] || done_valid[0] !== done_valid[1] ||
                quarantine[0] !== quarantine[1] || status[0] !== status[1])
                $fatal(1, "burst=%0d len=%0d control changed on cycle %0d", BURST, lease_length, cycles);
            if (tx_valid[0] && {tx_tlp[0],tx_empty[0]} !== {tx_tlp[1],tx_empty[1]})
                $fatal(1, "burst=%0d len=%0d posted bytes changed on cycle %0d", BURST, lease_length, cycles);
            if (tx_issue && tx_sop[0]) headers <= headers + 1;
            if (request[0].arvalid && mem_response.arready) remain <= int'(request[0].arlen) + 1;
            if (request[0].rready && mem_response.rvalid) begin
                remain <= remain - 1;
                read_index <= read_index + 1;
            end
        end
    end

    task automatic reset_case;
        @(negedge clk);
        reset_n = 0;
        bus_master = 1;
        malformed = 0;
        repeat (3) @(negedge clk);
        reset_n = 1;
    endtask

    task automatic launch(input int length);
        @(negedge clk);
        lease_length = 32'(length);
        cmd_host_span = 32'(((length + 31) & ~31) + 4);
        if (!(&cmd_ready)) $fatal(1, "candidate command could not retire and refill");
        cmd_valid = 1;
        @(negedge clk);
        cmd_valid = 0;
    endtask

    task automatic finish(input int expected, expected_headers, expected_reads);
        wait (done_valid[0]);
        repeat (3) @(negedge clk);
        if (!( &done_valid) || int'(status[0]) != expected || headers != expected_headers ||
            (expected_reads >= 0 && read_index != expected_reads) || quarantine[0] != (expected != 0))
            $fatal(1, "C2H report disagrees burst=%0d len=%0d status=%0d headers=%0d reads=%0d",
                   BURST, lease_length, status[0], headers, read_index);
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
    endtask

    initial begin
        reset_case();
        for (int size = 1; size <= 544; size++) begin
            launch(size);
            finish(0, (size + 31) / 32 + 1, (size + 31) / 32);
        end
        malformed = 1;
        launch(257);
        finish(5, 0, -1);
        reset_case();
        launch(263);
        wait (remain != 0);
        @(negedge clk);
        bus_master = 0;
        finish(2, 0, -1);
        $display("BURST_TAIL_PASS burst=%0d lengths=544 malformed=1 owner_loss=1", BURST);
        passed = 1;
    end
endmodule

module burst_tail_tb;
    wire single_pass, burst_pass;
    burst_tail_case single_read(single_pass);
    burst_tail_case #(.BURST(1)) multi_read(burst_pass);
    initial begin
        wait (single_pass && burst_pass);
        $finish;
    end
    initial begin
        #1000000;
        $fatal(1, "burst tail watchdog");
    end
endmodule
