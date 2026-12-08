`timescale 1ns/1ps

module hawkeye_pio_replay_tb;
    import hawkeye_frame_pkg::*;
    localparam logic [15:0] CARD = 16'h0200, HOST = 16'h0008;
    localparam logic [63:0] BANK_B = 64'h4000_0000;
    localparam logic [63:0] OUTPUT_OFFSET = 64'h0100_0000;
    localparam int COMMAND_WORDS = ($bits(frame_command_t) + 31) / 32;
    localparam int COMPLETION_WORDS = ($bits(frame_completion_t) + 31) / 32;
    logic clk_125m = 0;
    logic pcie_clk = 0;
    logic a_memory_clk = 0, b_memory_clk = 0;
    logic reset = 1;
    logic rx_valid = 0, tx_ready = 0, rx_sop = 0, rx_eop = 0;
    logic [7:0] rx_bar = 8'b1;
    logic [3:0] cfg_address = 4'hf;
    logic [31:0] cfg_value = 32'h00000040;
    logic [255:0] rx_data = 0;
    wire [255:0] tx_data = dut.pcie.tx_data;
    wire tx_valid = dut.pcie.tx_valid;
    wire [1:0] tx_empty = dut.pcie.tx_empty;
    logic [1:0] ready_history = 0;
    logic [7:0] tx_cycle = 0;
    logic a_ready, a_read_valid, b_ready, b_read_valid;
    wire [255:0] a_read_data, a_stored;
    wire [511:0] b_read_data, b_stored;
    wire [31:0] pr_readdata;
    wire pr_waitrequest;
    logic crc_error = 0;
    int data_writes, start_writes, stalled_cycles;
    int transactions = 0;

    always #4 clk_125m = !clk_125m;
    always #2 pcie_clk = !pcie_clk;
    always #2.5 a_memory_clk = !a_memory_clk;
    always #5 b_memory_clk = !b_memory_clk;

    hawkeye_prores_av1_fit dut (.clk_125m, .pr_readdata, .pr_waitrequest);
    arria10_pr_avmm_bfm pr_model (
        .clk(clk_125m), .isolated(dut.isolated), .crc_error, .stuck_start(1'b0),
        .first_word(32'h3951bc20), .last_word(32'h43fe7652),
        .pr_nreset(dut.pr_nreset), .pr_address(dut.pr_address), .pr_read(dut.pr_read),
        .pr_write(dut.pr_write), .pr_writedata(dut.pr_writedata), .pr_readdata,
        .pr_waitrequest, .data_writes, .start_writes, .stalled_cycles
    );
    two_slot_payload_emif_bfm a (.clk(a_memory_clk), .reset,
                    .read_request(dut.ddr.a_amm_read), .write_request(dut.ddr.a_amm_write),
                    .address(dut.ddr.a_amm_address), .burstcount(dut.ddr.a_amm_burstcount), .write_data(dut.ddr.a_amm_writedata),
                    .byte_enable(dut.ddr.a_amm_byteenable), .ready(a_ready),
                    .read_valid(a_read_valid), .read_data(a_read_data));
    assign b_ready = 1;
    assign b_read_valid = 0;
    assign b_read_data = 0;
    always @(posedge b_memory_clk) if (!reset && (dut.ddr.b_amm_read || dut.ddr.b_amm_write))
        $fatal(1, "inactive Bank B generated a DDR command");

    always @(posedge pcie_clk) begin
        ready_history <= {ready_history[0], tx_ready};
        tx_ready <= !tx_hold && tx_cycle[1:0] != 0;
        tx_cycle <= tx_cycle + 1'b1;
        if (!reset && tx_valid && !ready_history[1])
            $fatal(1, "PCIe transmit ignored two-cycle ready latency");
    end

    task automatic acquire_rx;
        do @(negedge pcie_clk); while (rx_busy);
        rx_busy = 1;
    endtask

    task automatic receive_tlp(input logic [255:0] data);
        acquire_rx();
        rx_data = data;
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 1;
        rx_bar = 1;
        @(negedge pcie_clk);
        rx_valid = 0;
        rx_busy = 0;
    endtask

    task automatic bar_write(input logic [31:0] offset, input logic [31:0] data);
        receive_tlp({96'd0, data, 32'd0, offset, HOST, 8'h45, 8'h0f, 32'h40000001});
    endtask

    task automatic bar_read(input logic [31:0] offset, output logic [31:0] result);
        do @(negedge pcie_clk); while (bar_read_busy);
        bar_read_busy = 1;
        receive_tlp({160'd0, offset, HOST, 8'h67, 8'h0f, 32'h00000001});
        do @(posedge pcie_clk); while (!tx_valid || tx_data[31:24] != 8'h4a);
        if (tx_empty != 1 || tx_data[127:0] != {32'd0, HOST, 8'h67, 1'b0, offset[6:0], CARD, 16'h4, 32'h4a000001})
            $fatal(1, "BAR read completion mismatch offset=%h packet=%h", offset, tx_data);
        result = tx_data[159:128];
        @(negedge pcie_clk);
        bar_read_busy = 0;
    endtask

    task automatic transact(input logic writing, input logic [7:0] register_address, input logic [31:0] operand,
                            input logic expected_error, output logic [31:0] result);
        logic [31:0] status;
        do @(negedge pcie_clk); while (transact_busy);
        transact_busy = 1;
        do bar_read(32'h818, status); while (!status[0]);
        if (status[3:1] != 0)
            $fatal(1, "unexpected mailbox status before request %h", status);
        if (writing)
            bar_write(32'h808, operand);
        bar_write(32'h810, {writing, 23'd0, register_address});
        do bar_read(32'h818, status); while (!status[1]);
        if (status[3] || status[2] != expected_error)
            $fatal(1, "control register %h returned status %h", register_address, status);
        bar_read(32'h820, result);
        bar_write(32'h828, 1);
        transactions++;
        transact_busy = 0;
    endtask

    task automatic set_address(input logic [63:0] address);
        logic [31:0] ignored;
        transact(1, 8'h70, address[31:0], 0, ignored);
        transact(1, 8'h71, address[63:32], 0, ignored);
    endtask

    `include "fixed_hevc_fixture.svh"
    localparam logic [63:0] HOST_INPUT = 64'h100001000, HOST_OUTPUT = 64'h101000000;
    localparam logic [63:0] SLOT_STRIDE = 64'h400000;
    localparam int COUNT = 24, INPUT_STRIDE = 65536, OUTPUT_STRIDE = 4980736;
    logic [31:0] value;
    logic tx_hold = 0, rx_busy = 0, bar_read_busy = 0, transact_busy = 0;
    logic wrong_completion = 0;
    int upload_sequence = -1, download_sequence = -1;
    int upload_next, download_next;
    logic [255:0] upload_tail_before;
    int read_requests = 0, payload_posts = 0, completed_uploads = 0, completed_downloads = 0;
    logic marker_seen = 0, opposite_dma_seen = 0, codec_upload_seen = 0;
    logic [7:0] fixture_inputs [COUNT*INPUT_STRIDE];
    logic [7:0] fixture_outputs [COUNT*OUTPUT_STRIDE];
    int capture_fd;
    time first_release_ns;
    bit native_started, host_upload_done, host_capture_done;
    int submitted_count = 0, issued_count = 0, fence_count = 0;
    int active_codec_frame = -1;
    time issue_time[COUNT], decoder_fence_time[COUNT];
    int active_while_tail = 0, active_while_upload = 0, memory_tail_codec = 0;
    int output_writes[COUNT];
    bit uploaded[COUNT], released[COUNT], fenced[COUNT];

    function automatic bit inside_range(input logic [63:0] address, finish, low, high);
        return address >= low && finish <= high && finish > address;
    endfunction

    function automatic bit raw_access(input logic [63:0] address, finish);
        return inside_range(address,finish,64'h800000,64'h1000000) ||
               inside_range(address,finish,64'h1a00000,64'h25dd800) ||
               inside_range(address,finish,64'h2600000,64'h29dd800);
    endfunction

    // The host tag selects source/output parity. It has no bearing on
    // which committed HEVC reference surface the single decoder reads.
    always @(posedge clk_125m) if (!reset) begin
        if (dut.codec_region.descriptor_issued) begin
            if (issued_count >= COUNT || !uploaded[issued_count] ||
                dut.codec_region.codec_command.tag.sequence_id != 32'(issued_count) ||
                dut.codec_region.codec_command.random_access != (issued_count % 3 == 0))
                $fatal(1,"codec issue violated packet fence, order or input access flag");
            active_codec_frame = issued_count;
            issue_time[issued_count] = $time;
            if (issued_count > 0 && !released[issued_count-1]) active_while_tail++;
            $display("HEVC_DUPLEX_ISSUED sequence=%0d bytes=%0d ns=%0t", issued_count, input_bytes[issued_count], $time);
            issued_count++;
        end
        if (dut.codec_region.codec_result_valid) begin
            if (fence_count != active_codec_frame || dut.codec_region.codec_result.tag.sequence_id != 32'(fence_count) ||
                dut.codec_region.codec_result.status != 0 || !dut.codec_region.codec_result.keyframe ||
                dut.codec_region.codec_result.output_length != 32'(output_bytes[fence_count]) ||
                output_writes[fence_count] != ((output_bytes[fence_count]+31)/32))
                $fatal(1,"fenced codec result violated tag, PCM IDR flag, complete memory writes or size, status=%h",
                    dut.codec_region.codec_result.status);
            fenced[fence_count] = 1;
            $display("HEVC_DUPLEX_CODEC_FENCE sequence=%0d bytes=%0d ns=%0t", fence_count, output_bytes[fence_count], $time);
            active_codec_frame = -1;
            fence_count++;
        end
    end

    always @(posedge a_memory_clk) if (!reset) begin
        if (active_codec_frame >= 0 && download_sequence >= 0 &&
            download_sequence != active_codec_frame && !released[download_sequence])
            memory_tail_codec++;
        if (active_codec_frame >= 0 && upload_sequence >= 0 &&
            upload_sequence != active_codec_frame && !uploaded[upload_sequence])
            active_while_upload++;
        if (dut.slot_a_arvalid && dut.slot_a_arready) begin
            logic [63:0] finish, base;
            finish = dut.slot_a_araddr + 32 * (64'(dut.slot_a_arlen)+1);
            if (active_codec_frame < 0) $fatal(1,"anonymous codec read");
            base = active_codec_frame[0] ? 64'h400000 : 0;
            if (dut.slot_a_araddr < 64'h800000) begin
                if (!inside_range(dut.slot_a_araddr,finish,base,base+64'(input_padded(active_codec_frame))))
                    $fatal(1,"scratch AR escaped the fenced owning packet");
            end else if (!raw_access(dut.slot_a_araddr,finish)) $fatal(1,"HEVC/PCM AR crossed a raw aperture %h-%h",
                                                                           dut.slot_a_araddr,finish);
            if (dut.slot_a_arid == 2 && decoder_fence_time[active_codec_frame] == 0) begin
                decoder_fence_time[active_codec_frame] = $time;
                $display("HEVC_DUPLEX_PCM_START sequence=%0d bytes=%0d ns=%0t",
                         active_codec_frame, output_bytes[active_codec_frame], $time);
            end
        end
        if (dut.slot_a_awvalid && dut.slot_a_awready) begin
            logic [63:0] base;
            if (active_codec_frame < 0) $fatal(1,"anonymous codec write");
            if (dut.slot_a_awid == 3) begin
                base = active_codec_frame[0] ? 64'h1500000 : 64'h1000000;
                if (fenced[active_codec_frame] ||
                    dut.slot_a_awaddr != base + 32*64'(output_writes[active_codec_frame]) ||
                    dut.slot_a_awaddr + 32 > base + 64'(output_padded(active_codec_frame)))
                    $fatal(1,"PCM output escaped or crossed its owning slot");
                output_writes[active_codec_frame]++;
            end else if (!raw_access(dut.slot_a_awaddr,dut.slot_a_awaddr+32)) $fatal(1,"decode AW escaped raw aperture %h",
                                                                                          dut.slot_a_awaddr);
        end
    end
    bit verbose_model;
    typedef struct packed {logic [63:0] address; logic [9:0] dwords;} read_request_t;
    read_request_t reads[$];

    function automatic int input_padded(input int seq);
        return (input_bytes[seq] + 31) & ~31;
    endfunction
    function automatic int output_padded(input int seq);
        return (output_bytes[seq] + 31) & ~31;
    endfunction
    function automatic logic [31:0] mark(input int seq);
        return 32'he3f94081 ^ 32'(seq);
    endfunction

    always @(posedge clk_125m) begin
        if (!reset && dut.dma_slot_block == 4'b0011)
            opposite_dma_seen <= 1;
        if (!reset && (|dut.dma_slot_block[1:0]) && !dut.codec_region.codec_quiesced &&
            dut.dma_slot_block != 4'b0011)
            codec_upload_seen <= 1;
    end

    logic c2h_continuation = 0;
    int posted_offset, posted_dwords;
    logic [7:0] posted_enables;

    task automatic check_posted_bytes(input int offset, input int dwords, input logic [7:0] enables,
                                      input int first_byte, input logic [127:0] packet_data);
        bit enabled;
        for (int lane = 0; lane < 16 && first_byte + lane < 4*dwords; lane++) begin
            int packet_byte;
            packet_byte = first_byte + lane;
            enabled = packet_byte < 4 ? enables[packet_byte] :
                      packet_byte >= 4*(dwords-1) ? enables[4+(packet_byte%4)] : 1;
            if (enabled) begin
                if (offset+packet_byte != download_next || download_next >= output_bytes[download_sequence] ||
                    packet_data[8*lane +: 8] !== fixture_outputs[download_sequence*OUTPUT_STRIDE+download_next])
                    $fatal(1, "exact PCM DMA output differs seq=%d byte=%d actual=%02x expected=%02x",
                           download_sequence, download_next, packet_data[8*lane +: 8],
                           fixture_outputs[download_sequence*OUTPUT_STRIDE+download_next]);
                $fwrite(capture_fd, "%c", packet_data[8*lane +: 8]);
                download_next++;
            end
        end
    endtask

    always @(posedge pcie_clk) begin : native_transmit_observer
        logic [63:0] address;
        int dwords, offset;
        if (!reset && tx_valid) begin
            if (c2h_continuation) begin
                if (dut.pcie.tx_sop || !dut.pcie.tx_eop ||
                    tx_empty != (posted_dwords <= 6 ? 2'd3 : 2'd2))
                    $fatal(1, "C2H continuation was split or interleaved");
                check_posted_bytes(posted_offset, posted_dwords, posted_enables, 16, tx_data[127:0]);
                c2h_continuation = 0;
            end else begin
                if (!dut.pcie.tx_sop) $fatal(1, "unexpected native TX continuation");
                address = {tx_data[95:64], tx_data[127:96]};
                dwords = int'(tx_data[9:0]);
                case (tx_data[31:24])
                    8'h20: begin
                        if (!dut.pcie.tx_eop || upload_sequence < 0 || dwords < 8 || dwords > 32 || (dwords & 7) != 0 ||
                            address != HOST_INPUT + 64'(upload_next) ||
                            upload_next + 4*dwords > input_padded(upload_sequence) ||
                            tx_data[63:32] != {CARD, 8'h1e, 8'hff} || tx_empty != 2)
                            $fatal(1, "bad native H2C range or request header seq=%d next=%d address=%h dwords=%d",
                                   upload_sequence, upload_next, address, dwords);
                        reads.push_back({address, 10'(dwords)});
                        read_requests++;
                        upload_next += dwords*4;
                    end
                    8'h60: begin
                        if (download_sequence < 0 || tx_data[63:48] != CARD || dwords < 1 || dwords > 8 ||
                            dut.pcie.tx_eop != (dwords <= 4) || tx_empty != (dwords <= 2 ? 2'd1 : 2'd0))
                            $fatal(1, "bad native C2H packet");
                        offset = int'(address - HOST_OUTPUT);
                        if (address == HOST_OUTPUT + 64'(output_padded(download_sequence))) begin
                            if (marker_seen || download_next != output_bytes[download_sequence] ||
                                dwords != 1 || tx_data[39:32] != 8'h0f || tx_data[159:128] != mark(download_sequence))
                                $fatal(1, "C2H marker overtook unverified DMA bytes");
                            marker_seen = 1;
                        end else begin
                            if (marker_seen || address < HOST_OUTPUT || offset != download_next)
                                $fatal(1, "C2H bytes escaped sequential capture offset=%d next=%d", offset, download_next);
                            check_posted_bytes(offset, dwords, tx_data[39:32], 0, tx_data[255:128]);
                            posted_offset = offset;
                            posted_dwords = dwords;
                            posted_enables = tx_data[39:32];
                            c2h_continuation = dwords > 4;
                            payload_posts++;
                        end
                    end
                    8'h4a: if (!dut.pcie.tx_eop) $fatal(1, "BAR completion was split");
                    default: $fatal(1, "unexpected physical-board TX packet %08x", tx_data[31:0]);
                endcase
            end
        end
    end

    task automatic host_completion(input read_request_t request);
        int origin, bytes_left, byte_rank, data_count, local_seq;
        logic [7:0] completion_tag;
        logic [255:0] completion;
        origin = int'(request.address - HOST_INPUT);
        bytes_left = int'(request.dwords) * 4;
        local_seq = upload_sequence;
        completion_tag = wrong_completion ? 8'h1f : 8'h1e;
        acquire_rx();
        completion = 0;
        completion[31:0] = {8'h4a, 14'd0, request.dwords};
        completion[43:32] = 12'(bytes_left);
        completion[67:64] = request.address[3:0];
        completion[70:68] = request.address[6:4];
        completion[79:72] = completion_tag;
        completion[95:80] = CARD;
        for (int i = 0; i < 16; i++)
            completion[128+8*i +: 8] = origin+i < input_bytes[local_seq] ?
                                       fixture_inputs[local_seq*INPUT_STRIDE+origin+i] : 8'hac;
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 0;
        rx_bar = 0;
        rx_data = completion;
        bytes_left -= 16;
        byte_rank = origin + 16;
        while (bytes_left > 0) begin
            @(negedge pcie_clk);
            completion = 0;
            data_count = bytes_left >= 32 ? 32 : bytes_left;
            for (int i = 0; i < data_count; i++)
                completion[8*i +: 8] = byte_rank+i < input_bytes[local_seq] ?
                                       fixture_inputs[local_seq*INPUT_STRIDE+byte_rank+i] : 8'hac;
            rx_sop = 0;
            rx_eop = bytes_left <= 32;
            rx_data = completion;
            byte_rank += data_count;
            bytes_left -= data_count;
        end
        @(negedge pcie_clk);
        rx_valid = 0;
        rx_eop = 0;
        rx_busy = 0;
    endtask

    initial begin : host_responder
        read_request_t request;
        forever begin
            @(negedge pcie_clk);
            if (reads.size() != 0) begin
                request = reads.pop_front();
                host_completion(request);
            end
        end
    end

    task automatic start_upload(input int seq);
        upload_sequence = seq;
        upload_next = 0;
        upload_tail_before = a.words[((seq%2)*4194304 + input_bytes[seq])/32];
        bar_write(32'h410, HOST_INPUT[31:0]);
        bar_write(32'h418, HOST_INPUT[63:32]);
        bar_write(32'h420, 32'(input_padded(seq)));
        bar_write(32'h428, 32'(input_bytes[seq]));
        bar_write(32'h430, seq[0] ? 32'd2 : 32'd0);
        bar_write(32'h438, 1);
    endtask

    task automatic fence_upload(input int seq);
        logic [31:0] data;
        do begin
            #20000;
            bar_read(32'h440, data);
        end while (!data[1]);
        if (data != 2 || upload_next != input_padded(seq)) $fatal(1, "H2C native fence differs seq=%d status=%h", seq, data);
        bar_read(32'h448, data);
        if (data != input_bytes[seq]) $fatal(1, "fenced H2C length differs");
        bar_write(32'h450, 1);
        do bar_read(32'h440, data); while (data != 0);
        // The model fills the guard before any TLP. The final native write
        // may contain host padding but its strobe must preserve the tail.
        for (int byte_index=input_bytes[seq]%32; byte_index<32; byte_index++)
            if (a.words[((seq%2)*4194304 + input_bytes[seq])/32][8*byte_index +: 8] != upload_tail_before[8*byte_index +: 8])
                $fatal(1, "H2C touched the unused byte after the packet file");
        completed_uploads++;
        $display("HEVC_DUPLEX_UPLOADED sequence=%0d bytes=%0d ns=%0t", seq, input_bytes[seq], $time);
        $fflush();
    endtask

    task automatic stage_frame(input int seq);
        logic [COMMAND_WORDS*32-1:0] words;
        logic [31:0] discarded;
        frame_command_t row;
        row = '0;
        row.tag.persona_epoch = 1;
        row.tag.stream_epoch = 0;
        row.tag.sequence_id = 32'(seq);
        row.random_access = seq % 3 == 0;
        row.pts = 64'(seq) * 90000 / 32;
        row.dts = row.pts;
        row.input_length = 32'(input_bytes[seq]);
        row.input_address = seq[0] ? SLOT_STRIDE : 64'd0;
        row.output_address = OUTPUT_OFFSET + (seq[0] ? 64'h0050_0000 : 64'd0);
        row.output_capacity = 32'h004c0000;
        row.output_buffer = 10 + 32'(seq[0]);
        words = (COMMAND_WORDS*32)'(row);
        for (int word_index = 0; word_index < COMMAND_WORDS; word_index++)
            transact(1, 8'h20 + 8'(word_index), words[32*word_index +: 32], 0, discarded);
    endtask

    task automatic pop_completion(input int seq);
        logic [COMPLETION_WORDS*32-1:0] words;
        frame_completion_t result;
        logic [31:0] csr;
        do begin
            #20000;
            transact(0, 8'h68, 0, 0, csr);
        end while (!csr[4]);
        for (int word_index = 0; word_index < COMPLETION_WORDS; word_index++) begin
            transact(0, 8'h40 + 8'(word_index), 0, 0, csr);
            words[32*word_index +: 32] = csr;
        end
        result = words[$bits(frame_completion_t)-1:0];
        if (result.tag != {32'd1, 32'd0, 32'(seq)} || result.status != 0 || result.output_length != output_bytes[seq] ||
            result.keyframe != 1 || result.pts != 64'(seq)*90000/32 || result.dts != result.pts)
            $fatal(1, "AVC exact-tag result differs seq=%d status=%h bytes=%d flags=%b data=%h",
                   seq, result.status, result.output_length, result.keyframe, result);
        transact(1, 8'h62, 1, 0, csr);
        $display("HEVC_DUPLEX_FENCED sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[seq], $time);
        $fflush();
    endtask

    task automatic start_capture(input int seq, input logic [31:0] stream_epoch);
        download_sequence = seq;
        download_next = 0;
        marker_seen = 0;
        bar_write(32'h490, HOST_OUTPUT[31:0]);
        bar_write(32'h498, HOST_OUTPUT[63:32]);
        bar_write(32'h4a0, 32'(output_padded(seq) + 32));
        bar_write(32'h4a8, mark(seq));
        bar_write(32'h4b0, 0);
        bar_write(32'h4b8, 1);
        bar_write(32'h4c0, stream_epoch);
        bar_write(32'h4c8, 32'(seq));
        bar_write(32'h4d0, 1);
    endtask

    task automatic fence_capture(input int seq);
        logic [31:0] data;
        wait (marker_seen);
        do bar_read(32'h4d8, data); while (!data[1]);
        if (data != 3 || download_next != output_bytes[seq])
            $fatal(1, "C2H fence did not wait for exact output and final marker");
        bar_write(32'h4e8, 1);
        do bar_read(32'h4d8, data); while (data[0]);
        if (data != 0) $fatal(1, "C2H terminal state did not clear after native ACK");
        completed_downloads++;
        $display("HEVC_DUPLEX_NATIVE_EXACT sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[seq], $time);
        $fflush();
    endtask

    task automatic stage_release_tag(input int seq, input int stream_epoch);
        logic [31:0] ignored;
        transact(1, 8'h78, 32'(seq), 0, ignored);
        transact(1, 8'h79, 32'(stream_epoch), 0, ignored);
        transact(1, 8'h7a, 1, 0, ignored);
    endtask

    task automatic release_frame(input int seq, input int stream_epoch, input bit expect_error);
        logic [31:0] ignored;
        stage_release_tag(seq, stream_epoch);
        transact(1, 8'h64, 1, expect_error, ignored);
    endtask

    initial begin : scenario
        string fixture_dir, out;
        int fd, loaded, reads_before, posts_before;
        $timeformat(-9, 0, "", 0);
        verbose_model = $test$plusargs("verbose-model");
        if (!$value$plusargs("fixture=%s", fixture_dir) || !$value$plusargs("capture=%s", out))
            $fatal(1, "pass +fixture and +capture paths");
        capture_fd = $fopen(out, "wb");
        if (capture_fd == 0) $fatal(1, "failed to open binary capture");
        for (int seq=0; seq<COUNT; seq++) begin
            fd = $fopen($sformatf("%s/frame-%0d.hevc",fixture_dir,seq), "rb");
            if (fd == 0) $fatal(1, "failed to open fixture input %d", seq);
            loaded = $fread(fixture_inputs,fd,seq*INPUT_STRIDE,input_bytes[seq]);
            $fclose(fd);
            if (loaded != input_bytes[seq]) $fatal(1, "wrong fixture input length %d/%d", loaded, input_bytes[seq]);
            fd = $fopen($sformatf("%s/output-%0d.h264",fixture_dir,seq), "rb");
            if (fd == 0) $fatal(1, "failed to open PCM oracle %d", seq);
            loaded = $fread(fixture_outputs,fd,seq*OUTPUT_STRIDE,output_bytes[seq]);
            $fclose(fd);
            if (loaded != output_bytes[seq]) $fatal(1, "wrong expected AV1 length %d/%d", loaded, output_bytes[seq]);
        end
        repeat (8) @(negedge pcie_clk);
        reset = 0;
        repeat (40) @(negedge pcie_clk);
        cfg_address = 3;
        cfg_value = 32'h0400;
        repeat (8) @(negedge pcie_clk);
        bar_read(32'h0, value);
        if (value != 32'h48454e44) $fatal(1, "legacy native signature changed");
        bar_read(32'h148, value);
        if (value != 32'h48534731) $fatal(1, "legacy scatter signature changed");
        bar_read(32'h400, value);
        if (value != 32'h48444331) $fatal(1, "H2C signature missing");
        bar_read(32'h480, value);
        if (value != 32'h48444332) $fatal(1, "C2H signature missing");
        transact(0, 8'h6b, 0, 0, value);
        if (value != 32'h48530102) $fatal(1, "two-slot mailbox capability changed");
        transact(0, 8'h02, 0, 0, value);
        if (value != 8) $fatal(1, "fit did not expose PCM persona 8");

        $display("HEVC_DUPLEX_IDENTIFIED persona=8 ns=%0t", $time);
        $fflush();
        first_release_ns = $time;
        $display("HEVC_DUPLEX_RELEASE_START ns=%0t", first_release_ns);
        native_started = 1;
        wait (host_upload_done && host_capture_done);
        if (submitted_count != COUNT || issued_count != COUNT || fence_count != COUNT ||
            completed_uploads != COUNT || completed_downloads != COUNT || active_while_tail == 0 ||
            memory_tail_codec == 0 || dut.recovery_required[0] || dut.slot_a_free != 2'b11)
            $fatal(1,"native scoreboard did not retire all exact bidirectional overlap");
        $display("PCM_NATIVE_OVERLAP issues_while_old_lease=%0d codec_memory_edges_while_old_lease=%0d codec_memory_edges_while_h2c=%0d",
                 active_while_tail,memory_tail_codec,active_while_upload);

        posts_before = payload_posts;
        reads_before = read_requests;
        wrong_completion = 1;
        start_upload(0);
        wait (read_requests > reads_before);
        do bar_read(32'h440, value); while (!value[1]);
        if (value != 32'h30f || dut.dma_slot_block != 4'b0001)
            $fatal(1, "bad native read completion did not isolate only its packet slot");
        bar_write(32'h450, 1);
        bar_read(32'h440, value);
        if (value != 32'h30f || dut.dma_slot_block != 4'b0001 || payload_posts != posts_before)
            $fatal(1, "quarantined transfer released slot or published bytes");
        $fclose(capture_fd);
        $display("HAWKEYE_HEVC_NATIVE_DUPLEX_EXACT frames=%0d read_tlps=%0d payload_posts=%0d transactions=%0d", COUNT, reads_before, payload_posts, transactions);
        $finish;
    end

    initial begin : producer
        logic [31:0] csr;
        wait (native_started);
        for (int seq=0; seq<COUNT; seq++) begin
            time due;
            due = first_release_ns + seq * 31_250_000;
            if ($time < due) #(due-$time);
            if (!dut.slot_a_free[seq[0]])
                do @(negedge clk_125m); while (!dut.slot_a_free[seq[0]]);
            stage_frame(seq);
            start_upload(seq);
            if (seq == 0) transact(1, 8'h60, 1, 1, csr);
            fence_upload(seq);
            uploaded[seq] = 1;
            do begin
                transact(0, 8'h68, 0, 0, csr);
                if (!csr[0]) #10000;
            end while (!csr[0]);
            $display("HEVC_DUPLEX_SUBMITTED sequence=%0d bytes=%0d ns=%0t", seq, input_bytes[seq], $time);
            transact(1, 8'h60, 1, 0, csr);
            submitted_count++;
            $fflush();
        end
        host_upload_done = 1;
    end

    initial begin : consumer
        logic [31:0] csr;
        wait (native_started);
        for (int seq=0; seq<COUNT; seq++) begin
            pop_completion(seq);
            if (!fenced[seq]) $fatal(1,"host popped before the codec write fence");
            if (seq == 0) stage_release_tag(seq, 0);
            start_capture(seq, 0);
            $display("HEVC_DUPLEX_C2H_START sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[seq], $time);
            if (seq == 0) transact(1, 8'h64, 1, 1, csr);
            fence_capture(seq);
            #1600000;
            if (seq == 0) release_frame(seq, 1, 1);
            release_frame(seq, 0, 0);
            released[seq] = 1;
            $display("HEVC_DUPLEX_RELEASED sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[seq], $time);
            $fflush();
        end
        // Permit the frame gate to clear the exact release pulse.
        repeat (4) @(negedge clk_125m);
        host_capture_done = 1;
    end

    initial begin : model_watchdog
        int limit_ns = 300000000;
        if ($value$plusargs("timeout-ns=%d",limit_ns) && limit_ns <= 0)
            $fatal(1, "timeout must be positive");
        #(limit_ns);
        $display("watchdog upload=%0d download=%0d read_tlps=%0d writes=%0d blocks=%b h2c=%d c2h=%d mailbox=%d",
                 upload_sequence, download_sequence, read_requests, payload_posts, dut.dma_slot_block,
                 dut.payload_dma.bulk_upload.upload_bar.state, dut.payload_dma.bulk_download.state, dut.mailbox_control.state);
        $fatal(1, "full native AVC→AV1 board transport watchdog");
    end

    initial forever begin
        #1000000;
        if (verbose_model) begin
            $display("HEVC_DUPLEX_PROGRESS ns=%0t reset=%b fit_n=%b hip_up=%b csr=%d upload=%d h2c=%d read_tlps=%d c2h=%d c2h_offset=%d dma_block=%b",
                     $time, reset, dut.fit_reset_n, dut.pcie.link_up, dut.mailbox_control.state, upload_sequence,
                     dut.payload_dma.bulk_upload.upload_bar.state, read_requests,
                     dut.payload_dma.bulk_download.state, download_next, dut.dma_slot_block);
            $fflush();
        end
    end
endmodule
