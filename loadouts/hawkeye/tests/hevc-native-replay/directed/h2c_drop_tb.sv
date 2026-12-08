`timescale 1ns/1ps
module hawkeye_dma_h2c_tb;
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0, link_up = 1, bus_master = 1, config_valid = 1;
    always #2 clk = !clk;
    logic [15:0] requester_id = 16'h0200;
    logic cmd_valid = 0, slot_granted = 0, cmd_ready, slot_held;
    logic cmd_bank = 0, cmd_slot = 0;
    logic [63:0] cmd_host_base = 0;
    logic [31:0] cmd_host_span = 0, cmd_length = 0;
    logic read_valid, read_data_offer, read_issue = 0;
    logic [255:0] read_tlp, rx_tlp = 0;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    logic mem_bank, done_valid, done_ready = 0, quarantine;
    logic [2:0] status;
    mem_request_t mem_request;
    mem_response_t mem_response;

    hawkeye_dma_h2c #(.DUAL_SLOT(1'b1), .COMPLETION_TIMEOUT(256), .STORE_TIMEOUT(256)) dut (.*);

    logic ref_cmd_ready, ref_slot_held, ref_read_valid, ref_mem_bank;
    logic ref_done_valid, ref_quarantine;
    logic [2:0] ref_status;
    logic [255:0] ref_read_tlp;
    mem_request_t ref_mem_request;
    hawkeye_dma_h2c_previous #(.DUAL_SLOT(1'b1), .COMPLETION_TIMEOUT(256), .STORE_TIMEOUT(256)) ref_dma (
        .clk, .reset_n, .link_up, .bus_master, .config_valid, .requester_id,
        .cmd_valid, .slot_granted, .cmd_ready(ref_cmd_ready), .slot_held(ref_slot_held),
        .cmd_bank, .cmd_slot, .cmd_host_base, .cmd_host_span, .cmd_length,
        .read_valid(ref_read_valid), .read_issue, .read_tlp(ref_read_tlp),
        .rx_tlp, .rx_valid, .rx_sop, .rx_eop, .rx_error, .mem_bank(ref_mem_bank),
        .mem_request(ref_mem_request), .mem_response, .done_valid(ref_done_valid), .done_ready,
        .quarantine(ref_quarantine), .status(ref_status)
    );
    always @(posedge clk) begin
        #0.25;
        if ({cmd_ready, slot_held, read_valid, read_tlp, mem_bank, mem_request, done_valid, quarantine, status} !==
            {ref_cmd_ready, ref_slot_held, ref_read_valid, ref_read_tlp, ref_mem_bank, ref_mem_request,
             ref_done_valid, ref_quarantine, ref_status})
            $fatal(1, "H2C V4/V5 command, response or data differs at cycle %0d", clocks);
    end


    logic amm_read, amm_write, amm_ready, amm_readdatavalid;
    logic [24:0] amm_address;
    logic [6:0] amm_burstcount;
    logic [255:0] amm_writedata, amm_readdata;
    logic [31:0] amm_byteenable;
    hawkeye_emif_batch #(.MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), .DEPTH(4),
                         .READ_WINDOW(2), .RANGE_SIZE(64'h800000), .INTERLEAVE_READS(1'b1)) bridge (
        .clk, .reset_n, .calibrated(1'b1), .idle(),
        .awvalid(mem_request.awvalid), .awready(mem_response.awready),
        .awaddr(mem_request.awaddr), .awid(mem_request.awid),
        .wvalid(mem_request.wvalid), .wready(mem_response.wready),
        .wdata(mem_request.wdata), .wstrb(mem_request.wstrb),
        .bvalid(mem_response.bvalid), .bready(mem_request.bready),
        .bresp(mem_response.bresp), .bid(mem_response.bid),
        .arvalid(mem_request.arvalid), .arready(mem_response.arready),
        .araddr(mem_request.araddr), .arlen(mem_request.arlen), .arid(mem_request.arid),
        .rvalid(mem_response.rvalid), .rready(mem_request.rready),
        .rlast(mem_response.rlast), .rresp(mem_response.rresp), .rid(mem_response.rid), .rdata(mem_response.rdata),
        .amm_read, .amm_write, .amm_ready, .amm_address, .amm_burstcount,
        .amm_writedata, .amm_byteenable, .amm_readdatavalid, .amm_readdata
    );

    logic corrupt_readback = 0, stall_ddr = 0;
    localparam int READ_DELAY = 75, MEMORY_WORDS = 256, MODEL_LENGTH = 4096;
    logic [255:0] memory_words [0:MEMORY_WORDS-1];
    logic [255:0] read_pipeline [0:READ_DELAY-1];
    logic [READ_DELAY-1:0] read_valid_pipeline = 0;
    int clocks = 0, writes = 0, retired = 0, pcie_delay = 3, start_cycle;
    wire [24:0] slot_base = cmd_slot ? 25'h20000 : 25'h0;
    wire [24:0] word_index = amm_address - slot_base;
    assign amm_ready = !stall_ddr && clocks % 7 != 0;
    assign amm_readdatavalid = read_valid_pipeline[READ_DELAY-1];
    assign amm_readdata = read_pipeline[READ_DELAY-1];

    always @(posedge clk) begin
        clocks <= clocks + 1;
        if (!reset_n) begin
            read_valid_pipeline <= 0;
            writes <= 0;
            retired <= 0;
            for (int i = 0; i < MEMORY_WORDS; i++)
                memory_words[i] <= {32{8'ha5}};
        end else begin
            read_valid_pipeline <= {read_valid_pipeline[READ_DELAY-2:0], amm_read && amm_ready};
            for (int i = 1; i < READ_DELAY; i++)
                read_pipeline[i] <= read_pipeline[i-1];
            if (amm_read && amm_ready)
                read_pipeline[0] <= memory_words[word_index] ^ (corrupt_readback && word_index == 0 ? 256'd1 : 256'd0);
            if ((amm_read || amm_write) && amm_ready && (int'(word_index) >= MEMORY_WORDS || amm_burstcount != 1))
                $fatal(1, "request escaped the granted slot");
            if (amm_write && amm_ready) begin
                writes <= writes + 1;
                for (int i = 0; i < 32; i++)
                    if (amm_byteenable[i])
                        memory_words[word_index][8*i +: 8] <= amm_writedata[8*i +: 8];
            end
            if (mem_request.bready && mem_response.bvalid)
                retired <= retired + 1;
        end
    end

    function automatic logic [7:0] source_byte(input int position);
        return 8'(position*13 + (position >> 8) + 7);
    endfunction

    task automatic reset;
        @(negedge clk);
        reset_n = 0;
        repeat (3) @(negedge clk);
        reset_n = 1;
    endtask

    task automatic submit(input logic [63:0] address, input int span, length, input bit slot);
        @(negedge clk);
        cmd_host_base = address;
        cmd_host_span = 32'(span);
        cmd_length = 32'(length);
        cmd_slot = slot;
        cmd_valid = 1;
        #1;
        if (!cmd_ready) $fatal(1, "upload did not accept its ownership grant");
        @(negedge clk);
        cmd_valid = 0;
    endtask

    task automatic issue(input logic [63:0] address, input int bytes);
        wait (read_valid);
        @(negedge clk);
        if (read_tlp[31:24] != 8'h20 || int'(read_tlp[9:0]) * 4 != bytes ||
            read_tlp[63:32] != {requester_id, 8'h1e, 8'hff} ||
            {read_tlp[95:64], read_tlp[127:96]} != address || !slot_held || mem_bank != cmd_bank)
            $fatal(1, "unexpected native read address or header");
        read_issue = 1;
        @(negedge clk);
        read_issue = 0;
    endtask

    task automatic complete_tlp(input int source_position, bytes, pending_bytes, lower_address,
                                input logic [7:0] tag, input bit bad_status);
        int consumed, lanes;
        repeat (pcie_delay) @(negedge clk);
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 0;
        rx_tlp = 0;
        rx_tlp[31:0] = 32'h4a000000 | 32'(bytes / 4);
        rx_tlp[63:32] = (bad_status ? 32'h00008000 : 0) | 32'(pending_bytes);
        rx_tlp[95:64] = {requester_id, tag, 1'b0, 7'(lower_address)};
        for (int i = 0; i < 16; i++)
            rx_tlp[128+8*i +: 8] = source_byte(source_position + i);
        consumed = 16;
        while (consumed < bytes) begin
            @(negedge clk);
            rx_tlp = 0;
            rx_sop = 0;
            lanes = bytes - consumed < 32 ? bytes - consumed : 32;
            for (int i = 0; i < lanes; i++)
                rx_tlp[8*i +: 8] = source_byte(source_position + consumed + i);
            consumed += lanes;
            rx_eop = consumed == bytes;
        end
        @(negedge clk);
        rx_valid = 0;
        rx_eop = 0;
    endtask

    task automatic receive_done(input int expected, n_writes, input bit blocked);
        wait (done_valid);
        @(negedge clk);
        if (int'(status) != expected || quarantine != blocked || writes != n_writes ||
            retired != n_writes || !slot_held)
            $fatal(1, "wrong terminal state status=%0d writes=%0d retired=%0d", status, writes, retired);
        repeat (2) begin
            @(negedge clk);
            if (!done_valid || cmd_ready) $fatal(1, "terminal did not hold under backpressure");
        end
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
        #1;
        if (done_valid || slot_held != blocked || cmd_ready == blocked)
            $fatal(1, "incorrect slot release or quarantine");
    endtask

    initial begin
        reset();
        repeat (5) begin
            @(negedge clk);
            if (cmd_ready || read_valid || slot_held) $fatal(1, "ownership bypass");
        end
        slot_granted = 1;
        submit(64'hffffffff_ffffffe0, 64, 64, 0);
        receive_done(1, 0, 0);
        submit(64'h100001fe0, 190, 197, 1);
        receive_done(1, 0, 0);
        bus_master = 0;
        submit(64'h100001fe0, 224, 197, 1);
        receive_done(2, 0, 0);
        bus_master = 1;

        submit(64'h100001fe0, 224, 197, 1);
        issue(64'h100001fe0, 32);
        complete_tlp(0, 32, 32, 96, 8'h1e, 0);
        issue(64'h100002000, 128);
        complete_tlp(32, 64, 128, 0, 8'h1e, 0);
        complete_tlp(96, 64, 64, 64, 8'h1e, 0);
        issue(64'h100002080, 64);
        complete_tlp(160, 64, 64, 0, 8'h1e, 0);
        receive_done(0, 7, 0);
        for (int i = 0; i < 512; i++) begin
            if (memory_words[i / 32][8*(i % 32) +: 8] != (i < 197 ? source_byte(i) : 8'ha5))
                $fatal(1, "payload or tail guard wrong at byte %0d", i);
        end
        $display("H2C exact 197 bytes using 3 PCIe reads and 7 fenced DDR writes");

        reset();
        submit(64'h100002020, 96, 95, 0);
        issue(64'h100002020, 96);
        complete_tlp(0, 32, 96, 32, 8'h1e, 0);
        complete_tlp(32, 64, 64, 64, 8'h1e, 0);
        receive_done(0, 3, 0);
        for (int i = 0; i < 128; i++) begin
            if (memory_words[i / 32][8*(i % 32) +: 8] != (i < 95 ? source_byte(i) : 8'ha5))
                $fatal(1, "96-byte request or masked tail changed at byte %0d", i);
        end
        $display("H2C exact 95 bytes using one 96-byte read and two completions");


        reset();
        corrupt_readback = 1;
        submit(64'h100002000, 256, 256, 0);
        issue(64'h100002000, 128);
        complete_tlp(0, 128, 128, 0, 8'h1e, 0);
        receive_done(5, 4, 0);
        if (read_valid) $fatal(1, "fault launched a successor read");
        corrupt_readback = 0;
        submit(64'h100002000, 32, 31, 0);
        issue(64'h100002000, 32);
        complete_tlp(0, 32, 32, 0, 8'h1e, 0);
        receive_done(0, 5, 0);

        reset();
        submit(64'h100002000, 128, 128, 0);
        issue(64'h100002000, 128);
        complete_tlp(0, 128, 128, 0, 8'h1e, 1);
        receive_done(3, 0, 1);
        reset();
        submit(64'h100002000, 32, 32, 0);
        issue(64'h100002000, 32);
        complete_tlp(0, 32, 32, 0, 8'h1f, 0);
        receive_done(3, 0, 1);
        reset();
        submit(64'h100002000, 32, 32, 0);
        issue(64'h100002000, 32);
        receive_done(4, 0, 1);
        reset();
        stall_ddr = 1;
        submit(64'h100002000, 32, 32, 0);
        issue(64'h100002000, 32);
        complete_tlp(0, 32, 32, 0, 8'h1e, 0);
        receive_done(4, 0, 1);
        reset();
        stall_ddr = 0;

        submit(64'h100002000, 32, 32, 0);
        wait (read_valid);
        @(negedge clk);
        link_up = 0;
        #1;
        if (read_valid || !read_data_offer) $fatal(1, "H2C link qualification escaped to its data offer");
        receive_done(2, 0, 0);
        reset();
        link_up = 1;
        submit(64'h100002000, 32, 32, 0);
        issue(64'h100002000, 32);
        link_up = 0;
        receive_done(2, 0, 1);
        reset();
        link_up = 1;
        pcie_delay = 150;
        submit(64'h100003000, MODEL_LENGTH, MODEL_LENGTH, 0);
        start_cycle = clocks;
        for (int address = 0; address < MODEL_LENGTH; address += 128) begin
            issue(64'h100003000 + 64'(address), 128);
            complete_tlp(address, 128, 128, 0, 8'h1e, 0);
        end
        wait (done_valid);
        $display("H2C_MODEL bytes=%0d cycles=%0d period_ns=4 pcie_delay_ns=600 emif_read_delay_ns=300",
                 MODEL_LENGTH, clocks - start_cycle);
        receive_done(0, MODEL_LENGTH/32, 0);
        for (int i = 0; i < MODEL_LENGTH; i++) begin
            if (memory_words[i / 32][8*(i % 32) +: 8] != source_byte(i))
                $fatal(1, "model throughput payload mismatch at byte %0d", i);
        end
        $display("H2C_V5_CYCLE_EXACT_PASS cycles=%0d link_drop=admission_and_outstanding", clocks);
        $display("HAWKEYE_H2C_PASS bounds, ownership, split completion, fenced writes, masked tail, stale tag quarantine, timeout");
        $finish;
    end
    initial begin
        #100000;
        $fatal(1, "H2C regression watchdog; state=%0d", dut.state);
    end
endmodule
