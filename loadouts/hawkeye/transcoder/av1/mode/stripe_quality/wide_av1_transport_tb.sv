`timescale 1ns/1ps

module wide_av1_transport_tb;
    import hawkeye_mem_pkg::*;

    localparam int CAPACITY = 131072;
    localparam logic [32:0] DDR_BASE = 33'h00f40000;
    localparam logic [63:0] HOST_BASE = 64'h100001000;
    localparam logic [31:0] MARKER = 32'h896172be;
    localparam logic [15:0] REQUESTER = 16'h0200;

    logic clk = 0, reset_n = 0;
    always #2 clk = !clk;

    logic start = 0, byte_valid = 0, byte_last = 0, source_done = 0;
    logic ready, writer_done, awvalid, wvalid, bready;
    logic awready, wready, bvalid;
    logic [7:0] byte_data, writer_status;
    logic [17:0] written_bytes;
    logic [32:0] awaddr;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    logic aw_pending, w_pending, write_line;
    logic [32:0] pending_address;
    logic [255:0] pending_line;
    logic [31:0] pending_mask;

    logic cmd_valid = 0, cmd_ready, lease_held, release_dma = 0;
    logic tx_valid, tx_sop, tx_eop, tx_issue, done_valid, quarantine, waiting_last = 0;
    logic [1:0] tx_empty;
    logic [2:0] dma_status;
    logic [255:0] tx_tlp;
    mem_request_t request;
    mem_response_t response, registered_response;

    logic [7:0] packet [CAPACITY];
    logic [7:0] ddr [CAPACITY];
    int cycles, writes, reads, copied = 0, markers = 0;
    int bytes_to_copy, marker_offset, span;
    int chunk_bytes, chunk_words;

    prores_av1_egress_writer writer (
        .clk, .rst(!reset_n), .start_valid(start), .start_ready(), .output_base(DDR_BASE), .cancel(1'b0),
        .byte_valid, .byte_last, .byte_ready(ready), .byte_data, .source_done, .source_status(8'd0),
        .done_valid(writer_done), .done_ready(1'b0), .done_status(writer_status), .done_bytes(written_bytes),
        .awvalid, .wvalid, .bready, .awready, .wready, .bvalid, .awaddr, .wdata, .wstrb, .bresp(2'd0), .bid(7'd3)
    );
    hawkeye_dma_c2h #(.DUAL_SLOT(1'b1)) c2h (
        .clk, .reset_n, .link_up(1'b1), .bus_master(1'b1), .config_valid(1'b1), .requester_id(REQUESTER),
        .cmd_valid, .lease_granted(writer_done), .lease_bank(1'b0), .lease_slot(1'b1), .lease_length(32'(written_bytes)),
        .cmd_ready, .lease_held, .cmd_host_base(HOST_BASE), .cmd_host_span(32'(span)), .cmd_marker(MARKER),
        .mem_bank(), .mem_request(request), .mem_response(response), .tx_valid, .tx_sop, .tx_eop, .tx_data_offer(),
        .tx_issue, .tx_empty, .tx_tlp, .done_valid, .quarantine, .done_ready(release_dma), .status(dma_status)
    );

    assign awready = reset_n && !aw_pending && cycles % 5 == 0;
    assign wready = reset_n && !w_pending && cycles % 3 != 1;
    assign write_line = aw_pending && w_pending && (!bvalid || bready);
    assign tx_issue = tx_valid && cycles % 4 != 0;
    always_comb begin
        response = registered_response;
        response.arready = reset_n && !registered_response.rvalid && cycles % 7 != 1;
    end

    always @(posedge clk) begin
        if (!reset_n) begin
            cycles <= 0;
            writes <= 0;
            reads <= 0;
            aw_pending <= 0;
            w_pending <= 0;
            bvalid <= 0;
            registered_response <= '0;
        end else begin
            cycles <= cycles + 1;
            if (awvalid && awready) begin
                aw_pending <= 1;
                pending_address <= awaddr;
            end
            if (wvalid && wready) begin
                w_pending <= 1;
                pending_line <= wdata;
                pending_mask <= wstrb;
            end
            if (bvalid && bready) bvalid <= 0;
            if (write_line) begin
                if (pending_address != DDR_BASE + 33'(writes * 32) || writes * 32 >= bytes_to_copy)
                    $fatal(1, "egress write escaped its slot");
                for (int lane = 0; lane < 32; lane++) begin
                    if (pending_mask[lane] != (writes * 32 + lane < bytes_to_copy))
                        $fatal(1, "egress tail guard was overwritten");
                    if (pending_mask[lane]) ddr[writes * 32 + lane] <= pending_line[8*lane +: 8];
                end
                writes <= writes + 1;
                aw_pending <= 0;
                w_pending <= 0;
                bvalid <= 1;
            end
            if (response.rvalid && request.rready) registered_response.rvalid <= 0;
            if (request.arvalid && response.arready) begin
                if (request.araddr != 64'(DDR_BASE) + 64'(reads * 32) || request.arlen != 0 || reads >= writes)
                    $fatal(1, "C2H read escaped the fenced packet");
                for (int lane = 0; lane < 32; lane++) registered_response.rdata[8*lane +: 8] <= ddr[reads * 32 + lane];
                registered_response.rvalid <= 1;
                registered_response.rid <= request.arid;
                registered_response.rresp <= 0;
                registered_response.rlast <= 1;
                reads <= reads + 1;
            end
        end
    end

    always @(posedge clk) begin
        if (reset_n && tx_issue) begin
            if (tx_sop) begin
                if (waiting_last || tx_tlp[31:24] != 8'h60 || tx_tlp[63:48] != REQUESTER || markers != 0)
                    $fatal(1, "invalid posted write");
                if ({tx_tlp[95:64], tx_tlp[127:96]} == HOST_BASE + 64'(marker_offset)) begin
                    if (copied != bytes_to_copy || tx_tlp[9:0] != 1 || !tx_eop || tx_empty != 1 ||
                        tx_tlp[39:32] != 8'h0f || tx_tlp[159:128] != MARKER)
                        $fatal(1, "marker was invalid or overtook payload");
                    markers++;
                end else begin
                    chunk_bytes = bytes_to_copy - copied < 32 ? bytes_to_copy - copied : 32;
                    chunk_words = (chunk_bytes + 3) / 4;
                    if (chunk_bytes <= 0 || {tx_tlp[95:64], tx_tlp[127:96]} != HOST_BASE + 64'(copied) ||
                        int'(tx_tlp[9:0]) != chunk_words || tx_eop != (chunk_words <= 4) ||
                        tx_empty != (chunk_words <= 2 ? 1 : 0))
                        $fatal(1, "invalid C2H address, length or framing");
                    for (int lane = 0; lane < 4; lane++) begin
                        if (tx_tlp[32+lane] != (lane < chunk_bytes) ||
                            tx_tlp[36+lane] != (chunk_words > 1 && lane + (chunk_words - 1) * 4 < chunk_bytes))
                            $fatal(1, "C2H tail byte enables were wrong");
                    end
                    for (int lane = 0; lane < 16 && lane < chunk_words * 4; lane++) begin
                        if (tx_tlp[128+8*lane +: 8] != (lane < chunk_bytes ? packet[copied+lane] : 8'd0))
                            $fatal(1, "first C2H beat corrupted packet byte %0d", copied+lane);
                    end
                    if (tx_eop) copied += chunk_bytes;
                    else waiting_last = 1;
                end
            end else begin
                if (!waiting_last || chunk_words <= 4 || !tx_eop || tx_empty != (chunk_words <= 6 ? 3 : 2))
                    $fatal(1, "invalid second C2H beat");
                for (int lane = 16; lane < chunk_words * 4; lane++) begin
                    if (tx_tlp[8*(lane-16) +: 8] != (lane < chunk_bytes ? packet[copied+lane] : 8'd0))
                        $fatal(1, "second C2H beat corrupted packet byte %0d", copied+lane);
                end
                copied += chunk_bytes;
                waiting_last = 0;
            end
        end
    end

    initial begin
        string input_file;
        if (!$value$plusargs("packet=%s", input_file) || !$value$plusargs("bytes=%d", bytes_to_copy) ||
            bytes_to_copy <= 65536 || bytes_to_copy > CAPACITY)
            $fatal(1, "expected a packet above 64 KiB and within the candidate slot capacity");
        $readmemh(input_file, packet, 0, bytes_to_copy - 1);
        marker_offset = (bytes_to_copy + 31) & ~31;
        span = marker_offset + 64;
        repeat (4) @(negedge clk);
        reset_n = 1;
        start = 1;
        @(negedge clk);
        start = 0;
        for (int offset = 0; offset < bytes_to_copy; offset++) begin
            byte_valid = 1;
            byte_data = packet[offset];
            byte_last = offset == bytes_to_copy - 1;
            do @(posedge clk); while (!ready);
            @(negedge clk);
        end
        byte_valid = 0;
        source_done = 1;
        wait (writer_done);
        @(negedge clk);
        if (writer_status != 0 || int'(written_bytes) != bytes_to_copy || writes != (bytes_to_copy + 31) / 32 || bvalid)
            $fatal(1, "egress fence truncated the result or preceded final write responses");
        if (!cmd_ready) $fatal(1, "C2H did not accept the egress fence");
        cmd_valid = 1;
        @(negedge clk);
        cmd_valid = 0;
        wait (done_valid);
        @(negedge clk);
        if (dma_status != 0 || quarantine || !lease_held || markers != 1 || copied != bytes_to_copy || reads != writes)
            $fatal(1, "C2H did not retire the complete fenced packet");
        release_dma = 1;
        @(negedge clk);
        if (lease_held) $fatal(1, "C2H retained ownership after acknowledgement");
        $display("WIDE_AV1_TRANSPORT bytes=%0d writes=%0d reads=%0d marker_offset=%0d", copied, writes, reads, marker_offset);
        $finish;
    end

    initial begin
        #2000000;
        $fatal(1, "wide transport simulation watchdog");
    end
endmodule
