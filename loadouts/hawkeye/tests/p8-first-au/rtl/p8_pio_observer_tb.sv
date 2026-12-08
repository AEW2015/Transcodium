`timescale 1ns/1ps
module p8_pio_observer_tb;
    localparam int DEPTH = 8;
    localparam logic [63:0] APERTURE = 64'h0400_0000;
    import hawkeye_mem_pkg::*;
    import hawkeye_frame_pkg::*;
    logic clk = 0, memory_clk = 0, reset_n = 0, allow_input = 1;
    always #4 clk = !clk;
    always #2.5 memory_clk = !memory_clk;
    logic request_valid, request_write, response_valid, response_error;
    logic request_ready;
    logic [7:0] request_address;
    logic [31:0] request_data, response_data;
    logic mem_valid, mem_ready, mem_write, mem_bank, reply_valid, reply_ready, reply_error;
    logic [63:0] mem_address;
    logic [31:0] mem_data, reply_data;
    logic [1:0] bank_valid, bank_ready, bank_write, bank_reply_valid, bank_reply_ready, bank_reply_error;
    logic [1:0][63:0] bank_address;
    logic [1:0][31:0] bank_data, bank_reply_data;
    mem_request_t native_request;
    mem_response_t native_response, persona_response;
    mem_request_t persona_request = '0;
    logic bridge_idle;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid;
    logic [24:0] amm_address;
    logic [255:0] amm_writedata, amm_readdata;
    logic [31:0] amm_byteenable;
    logic [6:0] amm_burstcount;
    logic [255:0] memory[64];
    logic [31:0] packet[487];
    int memory_cycles = 0, writes = 0, verifies = 0, peak_pool = 0;
    int write_failure_seen = 0;
    int observed_returns, mode;
    int request_delay = 0;
    logic [24:0] read_address;
    logic duplicate_pending;

    hawkeye_control_mailbox gate (
        .clk, .reset_n, .request_valid, .request_ready, .request_write, .request_address, .request_data,
        .response_valid, .response_ready(1'b1), .response_error, .response_data,
        .swap_ready(1'b1), .generation(32'd1), .running_persona_id(32'd8), .control_state(4'd2),
        .control_status(3'd1), .last_pr_status(3'd0), .failure_reason(3'd0), .isolated(1'b0),
        .stream_reset_ready(2'b01), .stream_reset_done(2'b00), .stream_epoch('0), .command_ready(2'b01),
        .input_available({1'b0, allow_input}), .completion('0), .completion_valid('0),
        .image_start_valid(1'b0), .image_persona_id('0), .image_abort(1'b0), .image_word_ready(1'b0),
        .memory_request_valid(mem_valid), .memory_request_ready(mem_ready), .memory_request_write(mem_write),
        .memory_request_bank(mem_bank), .memory_request_address(mem_address), .memory_request_data(mem_data),
        .memory_response_valid(reply_valid), .memory_response_ready(reply_ready),
        .memory_response_error(reply_error), .memory_response_data(reply_data)
    );
    hawkeye_host_memory_cdc cdc (
        .clk, .reset_n, .memory_clk({1'b0, memory_clk}), .memory_reset_n({1'b0, reset_n}),
        .request_valid(mem_valid), .request_ready(mem_ready), .request_bank(mem_bank), .request_write(mem_write),
        .request_address(mem_address), .request_data(mem_data),
        .response_valid(reply_valid), .response_ready(reply_ready), .response_error(reply_error), .response_data(reply_data),
        .bank_request_valid(bank_valid), .bank_request_ready(bank_ready), .bank_request_write(bank_write),
        .bank_request_address(bank_address), .bank_request_data(bank_data),
        .bank_response_valid(bank_reply_valid), .bank_response_ready(bank_reply_ready), .bank_response_error(bank_reply_error),
        .bank_response_data(bank_reply_data)
    );
    assign bank_ready[1] = 0;
    assign bank_reply_valid[1] = 0;
    assign bank_reply_error[1] = 0;
    assign bank_reply_data[1] = 0;
    hawkeye_host_emif_port host (
        .clk(memory_clk), .reset_n, .bridge_idle, .request_valid(bank_valid[0]), .request_ready(bank_ready[0]),
        .request_write(bank_write[0]), .request_address(bank_address[0]), .request_data(bank_data[0]),
        .response_valid(bank_reply_valid[0]), .response_ready(bank_reply_ready[0]),
        .response_error(bank_reply_error[0]), .response_data(bank_reply_data[0]),
        .persona_request, .persona_response, .bridge_request(native_request), .bridge_response(native_response)
    );
    hawkeye_emif_batch #(.MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), .BANK_BASE(64'd0), .RANGE_SIZE(APERTURE),
                        .READ_CHUNK(1), .DEPTH(DEPTH), .READ_WINDOW(16), .INTERLEAVE_READS(1'b1), .FIRST_AU_TRACE(1'b1)) batch (
        .clk(memory_clk), .reset_n, .calibrated(reset_n), .idle(bridge_idle),
        .awvalid(native_request.awvalid), .awready(native_response.awready), .awaddr(native_request.awaddr),
        .awid(native_request.awid), .wvalid(native_request.wvalid), .wready(native_response.wready),
        .wdata(native_request.wdata), .wstrb(native_request.wstrb),
        .bvalid(native_response.bvalid), .bready(native_request.bready), .bresp(native_response.bresp),
        .bid(native_response.bid), .arvalid(native_request.arvalid), .arready(native_response.arready),
        .araddr(native_request.araddr), .arlen(native_request.arlen), .arid(native_request.arid),
        .rvalid(native_response.rvalid), .rready(native_request.rready), .rlast(native_response.rlast),
        .rresp(native_response.rresp), .rid(native_response.rid), .rdata(native_response.rdata),
        .amm_read, .amm_write, .amm_address, .amm_writedata, .amm_byteenable, .amm_burstcount,
        .amm_ready, .amm_readdatavalid, .amm_readdata
    );
    assign amm_ready = reset_n && memory_cycles % 13 != 4 && memory_cycles % 13 != 5;

    always @(posedge memory_clk) if (!reset_n) begin
        memory_cycles <= 0;
        request_delay <= 0;
        amm_readdatavalid <= 0;
        duplicate_pending <= 0;
        observed_returns <= 0;
        writes <= 0;
        verifies <= 0;
        peak_pool <= 0;
        write_failure_seen <= 0;
    end else begin
        memory_cycles <= memory_cycles + 1;
        duplicate_pending <= mode == 1 && request_delay == 1;
        amm_readdatavalid <= request_delay == 1 || duplicate_pending;
        if (amm_readdatavalid) observed_returns <= observed_returns + 1;
        if (request_delay != 0) request_delay <= request_delay - 1;
        if (request_delay == 1)
            amm_readdata <= memory[read_address[5:0]] ^
                (mode == 3 && verifies == 2 ? (256'd1 << 32) : '0);
        if (int'(batch.count) > peak_pool) peak_pool <= int'(batch.count);
        if (amm_write && amm_ready) begin
            if (amm_address >= 64 || amm_burstcount != 1 || $countones(amm_byteenable) != 4)
                $fatal(1, "unexpected host write mask, burst or range");
            for (int lane = 0; lane < 32; lane++)
                if (amm_byteenable[lane]) memory[amm_address[5:0]][8*lane+:8] <= amm_writedata[8*lane+:8];
            // In case 2, writing lane 1 silently changes the retained bit in lane 0.
            // The selected-lane readback still agrees with the requested write.
            if (mode == 2 && writes == 1) memory[0][0] <= ~memory[0][0];
            writes <= writes + 1;
        end
        if (amm_read && amm_ready) begin
            if (amm_address >= 64 || amm_burstcount != 1 || request_delay != 0)
                $fatal(1, "unexpected verify read or old read debt");
            read_address <= amm_address;
            request_delay <= 7;
            verifies <= verifies + 1;
        end
        if (native_response.bvalid && native_request.bready && native_response.bresp != 0) begin
            if (native_response.bresp != 2 || native_response.bid != 7'h7f)
                $fatal(1, "the injected readback was not an ordered SLVERR");
            write_failure_seen <= write_failure_seen + 1;
        end
    end

    task automatic csr(input bit wr, input logic [7:0] addr, input logic [31:0] value,
                       input bit expected_error, input logic [31:0] expected_reply = 0);
        @(negedge clk);
        while (!request_ready) @(negedge clk);
        request_valid = 1;
        request_write = wr;
        request_address = addr;
        request_data = value;
        @(negedge clk);
        request_valid = 0;
        while (!response_valid) @(negedge clk);
        if (response_error != expected_error || (!wr && response_data != expected_reply))
            $fatal(1, "DEPTH %0d CSR %h reply error %0d data %08h", DEPTH, addr, response_error, response_data);
    endtask

    task automatic boot(input int selected_mode);
        @(negedge clk);
        reset_n = 0;
        mode = selected_mode;
        request_valid = 0;
        persona_request = '0;
        for (int row = 0; row < 64; row++) memory[row] = {32{8'ha5}};
        repeat (8) @(negedge clk);
        reset_n = 1;
        repeat (15) @(negedge clk);
        csr(1, 8'h70, 0, 0);
        csr(1, 8'h71, 0, 0);
    endtask

    task automatic read_line(input int line, input logic [255:0] expected);
        @(negedge memory_clk);
        persona_request.arvalid = 1;
        persona_request.araddr = 64'(32 * line);
        do @(posedge memory_clk); while (!persona_response.arready);
        @(negedge memory_clk);
        persona_request.arvalid = 0;
        do @(negedge memory_clk); while (!persona_response.rvalid);
        if (persona_response.rresp != 0 || persona_response.rid != 0 ||
            !persona_response.rlast || persona_response.rdata !== expected)
            $fatal(1, "unexpected persona scratch read case=%d line=%d", mode, line);
        persona_request.rready = 1;
        @(negedge memory_clk);
        persona_request.rready = 0;
    endtask

    task automatic full_upload(input int selected_mode);
        logic [255:0] expected;
        logic [255:0] signature;
        boot(selected_mode);
        for (int word = 0; word < 487; word++) begin
            csr(1, 8'h72, packet[word], 0);
            if (word < 2 && batch.first_au_trace.csr[41] !== 32'(word+1))
                $fatal(1, "unexpected qualification before descriptor at word %d", word+1);
        end
        csr(0, 8'h70, 0, 0, 1948);
        if (writes != 487 || verifies != 487 || peak_pool != 1 || write_failure_seen != 0 ||
            observed_returns != (selected_mode == 1 ? 974 : 487))
            $fatal(1, "native command and response counts differ for mode %d", selected_mode);
        if (batch.first_au_trace.csr[41] !== 32'h400001e7 ||
            batch.first_au_trace.csr[45] !== 0 || batch.first_au_trace.csr[4] !== 61 ||
            batch.first_au_trace.csr[16] !== packet[0])
            $fatal(1, "stored selected-word verification trace differs");
        for (int line = 0; line < 61; line++) begin
            expected = {32{8'ha5}};
            for (int lane = 0; lane < 8 && line*8+lane < 487; lane++)
                expected[32*lane +:32] = packet[line*8+lane];
            if (selected_mode == 2 && line == 0) expected[0] = ~expected[0];
            read_line(line, expected);
        end
        for (int lane = 0; lane < 8; lane++) signature[32*lane +:32] = batch.first_au_trace.csr[8+lane];
        $display("PIO_OBSERVER_FULL mode=%0d host_ok=487 native_writes=%0d native_reads=%0d raw_return_pulses=%0d stored_flags=%08x stored_signature=%064x",
                 selected_mode, writes, verifies, observed_returns, batch.first_au_trace.csr[41], signature);
    endtask

    initial begin
        string input_file;
        if (!$value$plusargs("input=%s", input_file)) $fatal(1, "pass the exact P8 input words");
        $readmemh(input_file, packet);
        full_upload(0);
        full_upload(1);
        full_upload(2);
        boot(3);
        csr(1, 8'h72, packet[0], 0);
        csr(1, 8'h72, packet[1], 1);
        csr(0, 8'h70, 0, 0, 4);
        if (batch.first_au_trace.csr[41] !== 32'h00000002 || write_failure_seen != 1)
            $fatal(1, "readback check failure and observer event were conflated");
        csr(1, 8'h72, packet[1], 0);
        csr(0, 8'h70, 0, 0, 8);
        if (batch.first_au_trace.csr[41] !== 32'h20000002 || batch.first_au_trace.csr[45] !== 32'hc8000002 ||
            batch.first_au_trace.csr[47] !== 32'hf0 || batch.first_au_trace.csr[48] !== 32'hf00)
            $fatal(1, "a rejected-write retry did not report the observed duplicate verification");
        $display("PIO_OBSERVER_RETRY host_ok=2 host_reject=1 stored_flags=%08x reason=%08x observed_keep=%08x expected_keep=%08x",
                 batch.first_au_trace.csr[41], batch.first_au_trace.csr[45],
                 batch.first_au_trace.csr[47], batch.first_au_trace.csr[48]);
        $display("P8_PIO_OBSERVER_PASS");
        $finish;
    end

    initial begin
        #6_000_000;
        $fatal(1, "PIO observer watchdog");
    end
endmodule
