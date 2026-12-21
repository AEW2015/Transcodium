`timescale 1ns/1ps

module hawkeye_pio_replay_tb;
    import hawkeye_frame_pkg::*;
    localparam logic [15:0] CARD = 16'h0200, HOST = 16'h0008;
    localparam logic [63:0] BANK_B = 64'h4000_0000;
    localparam logic [63:0] OUTPUT_OFFSET = 64'h0100_0000;
    localparam logic [63:0] OUTPUT_STRIDE = 64'h0050_0000;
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
        receive_tlp({160'd0, offset, HOST, 8'h67, 8'h0f, 32'h00000001});
        do @(posedge pcie_clk); while (!tx_valid || !dut.pcie.tx_sop || tx_data[31:24] != 8'h4a);
        if (tx_empty != 1 || tx_data[127:0] != {32'd0, HOST, 8'h67, 1'b0, offset[6:0], CARD, 16'h4, 32'h4a000001})
            $fatal(1, "BAR read completion mismatch offset=%h packet=%h", offset, tx_data);
        result = tx_data[159:128];
        @(negedge pcie_clk);
    endtask

    task automatic transact(input logic writing, input logic [7:0] register_address, input logic [31:0] operand,
                            input logic expected_error, output logic [31:0] result);
        logic [31:0] status;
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
    endtask

    task automatic set_address(input logic [63:0] address);
        logic [31:0] ignored;
        transact(1, 8'h70, address[31:0], 0, ignored);
        transact(1, 8'h71, address[63:32], 0, ignored);
    endtask

    `include "fixed_avc_fixture.svh"
    localparam logic [63:0] HOST_INPUT = 64'h100001000, HOST_OUTPUT = 64'h100500000;
    localparam logic [63:0] SLOT_STRIDE = 64'h400000;
    localparam int INPUT_STRIDE = 3150000, ORACLE_STRIDE = 3150000;
    logic [31:0] value;
    logic tx_hold = 0, rx_busy = 0;
    logic wrong_completion = 0;
    int upload_sequence = -1, download_sequence = -1;
    int upload_next, download_next;
    logic [255:0] upload_tail_before;
    int read_requests = 0, payload_posts = 0, completed_uploads = 0, completed_downloads = 0;
    logic marker_seen = 0, opposite_dma_seen = 0, codec_upload_seen = 0;
    logic output_held_during_opposite_decode = 0;
    logic [7:0] fixture_inputs [12*INPUT_STRIDE];
    logic [7:0] fixture_outputs [12*OUTPUT_STRIDE];
    int capture_fd;
    bit verbose_model;
    typedef struct packed {logic [63:0] address; logic [9:0] dwords;} read_request_t;
    read_request_t reads[$];

    function automatic int fixture_index(input int seq);
        return ($test$plusargs("egress-write-fault") && (seq == 0 || seq == 2)) ? 6 : seq;
    endfunction

    function automatic int input_padded(input int seq);
        return (input_bytes[fixture_index(seq)] + 31) & ~31;
    endfunction
    function automatic int output_padded(input int seq);
        return (output_bytes[fixture_index(seq)] + 31) & ~31;
    endfunction
    function automatic logic [31:0] mark(input int seq);
        return 32'he3f94081 ^ 32'(seq);
    endfunction

    always @(posedge clk_125m) begin
        if (!reset && dut.dma_slot_block == 4'b0011)
            opposite_dma_seen <= 1;
        if (!reset && (|dut.dma_slot_block[1:0]) && dut.codec_region.codec.stage.source.active &&
            dut.dma_slot_block != 4'b0011)
            codec_upload_seen <= 1;
        if (!reset && dut.codec_region.host_lease_valid && dut.codec_region.codec.stage.source.source.decode_active &&
            dut.codec_region.codec.stage.decode_slot != dut.codec_region.lease_tag.sequence_id[0])
            output_held_during_opposite_decode <= 1;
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
                if (offset+packet_byte != download_next || download_next >= output_bytes[fixture_index(download_sequence)] ||
                    packet_data[8*lane +: 8] !== fixture_outputs[fixture_index(download_sequence)*ORACLE_STRIDE+download_next])
                    $fatal(1, "exact PCM DMA output differs seq=%d byte=%d actual=%02x expected=%02x",
                           download_sequence, download_next, packet_data[8*lane +: 8],
                           fixture_outputs[fixture_index(download_sequence)*ORACLE_STRIDE+download_next]);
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
                        if (!dut.pcie.tx_eop || upload_sequence < 0 || dwords < 8 || dwords > 64 || (dwords & 7) != 0 || int'(address[7:0]) + 4*dwords > 256 ||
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
                            if (marker_seen || download_next != output_bytes[fixture_index(download_sequence)] ||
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

    task automatic host_completion_part(input read_request_t request, input int offset, input int part_bytes);
        int origin, bytes_left, byte_rank, data_count, local_seq;
        logic [7:0] completion_tag;
        logic [255:0] completion;
        logic [6:0] lower_address;
        origin = int'(request.address - HOST_INPUT) + offset;
        bytes_left = part_bytes;
        lower_address = request.address[6:0] + 7'(offset);
        local_seq = upload_sequence;
        completion_tag = wrong_completion ? 8'h1f : 8'h1e;
        acquire_rx();
        completion = 0;
        completion[31:0] = {8'h4a, 14'd0, 10'(part_bytes / 4)};
        completion[43:32] = 12'(int'(request.dwords) * 4 - offset);
        completion[67:64] = lower_address[3:0];
        completion[70:68] = lower_address[6:4];
        completion[79:72] = completion_tag;
        completion[95:80] = CARD;
        for (int i = 0; i < 16; i++)
            completion[128+8*i +: 8] = origin+i < input_bytes[fixture_index(local_seq)] ?
                                       fixture_inputs[fixture_index(local_seq)*INPUT_STRIDE+origin+i] : 8'hac;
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
                completion[8*i +: 8] = byte_rank+i < input_bytes[fixture_index(local_seq)] ?
                                       fixture_inputs[fixture_index(local_seq)*INPUT_STRIDE+byte_rank+i] : 8'hac;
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

    int full_h2c_reads, split_full_h2c_reads, dma_c2h_reads, dma_c2h_eight, dma_c2h_beats;
    int dma_c2h_slot_beats [12];
    always @(posedge a_memory_clk) if (!reset &&
         dut.payload_dma.bulk_download.bank_request[0].arvalid && dut.payload_dma.bulk_download.bank_response[0].arready) begin
        int beats;
        logic [63:0] expected_address;
        beats = int'(dut.payload_dma.bulk_download.bank_request[0].arlen) + 1;
        expected_address = (download_sequence[0] ? 64'h01500000 : 64'h01000000) +
                           64'(dma_c2h_slot_beats[download_sequence] * 32);
        if (download_sequence < 0 || download_sequence >= 12 || beats > 8 ||
            dut.payload_dma.bulk_download.bank_request[0].araddr != expected_address)
            $fatal(1, "P4 C2H burst changed tag range or order");
        dma_c2h_reads++;
        if (beats == 8) dma_c2h_eight++;
        dma_c2h_beats += beats;
        dma_c2h_slot_beats[download_sequence] += beats;
    end

    task automatic trace_transport;
        $display("P4_MODEL_TRANSPORT h2c_full=%0d h2c_split=%0d c2h_reads=%0d c2h_eight=%0d c2h_beats=%0d",
                 full_h2c_reads, split_full_h2c_reads, dma_c2h_reads, dma_c2h_eight, dma_c2h_beats);
    endtask

    task automatic host_completion(input read_request_t request);
        int total, first;
        total = int'(request.dwords) * 4;
        first = 128 - int'(request.address[6:0]);
        if (first > total) first = total;
        if (total > 256 || first > 128 || total - first > 128)
            $fatal(1, "P4 H2C request or RCB part exceeded the wide transfer bound");
        if (total == 256) begin
            full_h2c_reads++;
            if (first == 128) split_full_h2c_reads++;
        end
        host_completion_part(request, 0, first);
        if (total > first)
            host_completion_part(request, first, total - first);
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
        upload_tail_before = a.words[((seq%2)*4194304 + input_bytes[fixture_index(seq)])/32];
        bar_write(32'h410, HOST_INPUT[31:0]);
        bar_write(32'h418, HOST_INPUT[63:32]);
        bar_write(32'h420, 32'(input_padded(seq)));
        bar_write(32'h428, 32'(input_bytes[fixture_index(seq)]));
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
        if (data != input_bytes[fixture_index(seq)]) $fatal(1, "fenced H2C length differs");
        bar_write(32'h450, 1);
        do bar_read(32'h440, data); while (data != 0);
        // The model fills the guard before any TLP. The final native write
        // may contain host padding but its strobe must preserve the tail.
        for (int byte_index=input_bytes[fixture_index(seq)]%32; byte_index<32; byte_index++)
            if (a.words[((seq%2)*4194304 + input_bytes[fixture_index(seq)])/32][8*byte_index +: 8] != upload_tail_before[8*byte_index +: 8])
                $fatal(1, "H2C touched the unused byte after the packet file");
        completed_uploads++;
        $display("AVC_DUPLEX_UPLOADED sequence=%0d bytes=%0d ns=%0t", seq, input_bytes[fixture_index(seq)], $time);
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
        row.random_access = 1;
        row.pts = 64'(seq);
        row.dts = 64'(seq);
        row.input_length = 32'(input_bytes[fixture_index(seq)]);
        row.input_address = seq[0] ? SLOT_STRIDE : 64'd0;
        row.output_address = OUTPUT_OFFSET + (seq[0] ? OUTPUT_STRIDE : 64'd0);
        row.output_capacity = 32'h4c0000;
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
        if (result.tag != {32'd1, 32'd0, 32'(seq)} || result.status != 0 || result.output_length != output_bytes[fixture_index(seq)] ||
            result.keyframe != 1'b1 || result.pts != 64'(seq) || result.dts != 64'(seq))
            $fatal(1, "AVC exact-tag result differs seq=%d status=%h bytes=%d flags=%b data=%h",
                   seq, result.status, result.output_length, result.keyframe, result);
        transact(1, 8'h62, 1, 0, csr);
        $display("AVC_DUPLEX_FENCED sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[fixture_index(seq)], $time);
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
        if (data != 3 || download_next != output_bytes[fixture_index(seq)])
            $fatal(1, "C2H fence did not wait for exact output and final marker");
        bar_write(32'h4e8, 1);
        do bar_read(32'h4d8, data); while (data[0]);
        if (data != 0) $fatal(1, "C2H terminal state did not clear after native ACK");
        completed_downloads++;
        $display("AVC_DUPLEX_NATIVE_EXACT sequence=%0d bytes=%0d ns=%0t", seq, output_bytes[fixture_index(seq)], $time);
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

    // Sample the two accounting domains independently. The count includes
    // each fully issued pair until its B response is consumed in that domain.
    int writer_credit_peak, owner_credit_peak, native_write_faults, writer_bad_debt;
    int writer_pairs, writer_responses, owner_pairs, owner_responses;
    always @(posedge clk_125m) if (!reset) begin
        if (int'(dut.codec_region.codec.stage.writer.pending_b) > writer_credit_peak)
            writer_credit_peak <= int'(dut.codec_region.codec.stage.writer.pending_b);
        if (dut.codec_region.codec.stage.writer.send_pair) writer_pairs <= writer_pairs + 1;
        if (dut.codec_region.codec.stage.writer.receive_b) writer_responses <= writer_responses + 1;
        if (dut.codec_region.codec.stage.writer.bad_b)
            writer_bad_debt <= int'(dut.codec_region.codec.stage.writer.pending_b);
    end
    always @(posedge a_memory_clk) if (!reset) begin
        if (int'(dut.codec_region.codec.stage.egress_b_pending) > owner_credit_peak)
            owner_credit_peak <= int'(dut.codec_region.codec.stage.egress_b_pending);
        if (dut.codec_region.codec.stage.egress_issued) owner_pairs <= owner_pairs + 1;
        if (dut.codec_region.codec.stage.egress_retires) begin
            owner_responses <= owner_responses + 1;
            if (dut.codec_region.codec.stage.bresp == 2'b10) native_write_faults <= native_write_faults + 1;
        end
    end

    task automatic require_credits_idle;
        logic [31:0] csr;
        logic drained;
        drained = 0;
        for (int attempt=0; attempt<64 && !drained; attempt++) begin
            #100;
            transact(0, 8'h68, 0, 0, csr);
            drained = (csr[13:12] == 2'b11 && !csr[6] && !csr[4] &&
                       dut.dma_slot_block == 0 && dut.a_idle &&
                       dut.codec_region.codec.stage.writer.pending_b == 0 &&
                       dut.codec_region.codec.stage.egress_b_pending == 0 &&
                       !dut.codec_region.codec.stage.capture_busy && !dut.codec_region.host_lease_valid);
        end
        if (!drained || dut.recovery_required[0] || writer_pairs != writer_responses ||
            owner_pairs != owner_responses || writer_responses != owner_responses)
            $fatal(1, "native idle left egress credit, lease or DDR debt writer=%0d/%0d owner=%0d/%0d csr=%h",
                   writer_pairs, writer_responses, owner_pairs, owner_responses, csr);
    endtask

    task automatic run_native_write_fault;
        logic [COMPLETION_WORDS*32-1:0] words;
        frame_completion_t rejected;
        logic [31:0] csr;
        int rejected_pairs;
        start_upload(0);
        fence_upload(0);
        stage_frame(0);
        transact(1, 8'h60, 1, 0, csr);
        do begin
            #20000;
            transact(0, 8'h68, 0, 0, csr);
        end while (!csr[4]);
        for (int word_index=0; word_index<COMPLETION_WORDS; word_index++) begin
            transact(0, 8'h40 + 8'(word_index), 0, 0, csr);
            words[32*word_index+:32] = csr;
        end
        rejected = words[$bits(frame_completion_t)-1:0];
        if (!a.fault_fired || native_write_faults != 1 || writer_bad_debt < 2 ||
            rejected.tag != {32'd1, 32'd0, 32'd0} || rejected.status != 8'ha2 ||
            rejected.output_length != 0 || rejected.keyframe)
            $fatal(1, "DDR verification error did not fence a zero-byte result: tag=%h status=%h bytes=%0d debt=%0d",
                   rejected.tag, rejected.status, rejected.output_length, writer_bad_debt);
        transact(1, 8'h62, 1, 0, csr);
        // The mailbox rejects even staging a release tag without a lease.
        transact(1, 8'h78, 0, 1, csr);
        require_credits_idle();
        if (payload_posts != 0 || writer_pairs <= 32)
            $fatal(1, "failed transaction published bytes or missed exercised write debt");
        rejected_pairs = writer_pairs;
        $display("PCM_NATIVE_WRITE_ERROR_FENCED status=162 bytes=0 writer_pairs=%0d writer_bad_debt=%0d ns=%0t",
                 rejected_pairs, writer_bad_debt, $time);
        $fflush();

        // Repeat picture zero under a new legal tag on the same parity.
        // AVC must still use the initial IDR picture ID.
        start_upload(2);
        fence_upload(2);
        stage_frame(2);
        transact(1, 8'h60, 1, 0, csr);
        pop_completion(2);
        release_frame(0, 0, 1);
        start_capture(2, 0);
        fence_capture(2);
        release_frame(2, 0, 0);
        require_credits_idle();
        if (native_write_faults != 1 || completed_uploads != 2 || completed_downloads != 1)
            $fatal(1, "native fault recovery did not leave exactly one successful capture");
        $display("PCM_NATIVE_WRITE_FAULT_PASS rejected_pairs=%0d writer_pairs=%0d writer_responses=%0d owner_pairs=%0d owner_responses=%0d writer_credit_peak=%0d owner_credit_peak=%0d writer_bad_debt=%0d payload_posts=%0d drained_ns=%0t",
                 rejected_pairs, writer_pairs, writer_responses, owner_pairs, owner_responses,
                 writer_credit_peak, owner_credit_peak, writer_bad_debt, payload_posts, $time);
        $fflush();
    endtask
    // Native requests and completions traverse the complete PCIe and DDR
    // shell. Each host operation uses the production BAR registers. Schedule
    // all six input releases on the absolute grid, with no early H2C start.
    task automatic run_paced_native;
        localparam time RELEASE_PERIOD = 31_250_000;
        time origin, upload_started[12], uploaded_at[12], submitted_at[12];
        time fenced_at[12], fetched_at[12];
        int next_input = 0, pending_upload = -1, ready = -1, pending_output = -1, retired = 0;
        logic staged = 0;
        logic [31:0] regs;
        origin = $time + 1_000_000;
        while (retired < 12) begin
            #10000;
            if (pending_output != -1 && marker_seen) begin
                fence_capture(pending_output);
                release_frame(pending_output, 0, 0);
                fetched_at[pending_output] = $time;
                retired++;
                pending_output = -1;
            end
            if (pending_upload != -1) begin
                bar_read(32'h440, regs);
                if (regs[1]) begin
                    fence_upload(pending_upload);
                    uploaded_at[pending_upload] = $time;
                    ready = pending_upload;
                    pending_upload = -1;
                end
            end
            if (retired == 12) break;
            if (ready >= 0) begin
                transact(0, 8'h68, 0, 0, regs);
                if (!staged && !regs[2]) begin
                    stage_frame(ready);
                    staged = 1;
                    transact(0, 8'h68, 0, 0, regs);
                end
                if (staged && regs[0]) begin
                    transact(1, 8'h60, 1, 0, regs);
                    submitted_at[ready] = $time;
                    ready = -1;
                    staged = 0;
                end
            end
            if (next_input < 12 && pending_upload == -1 && ready == -1 && $time >= origin + RELEASE_PERIOD*next_input) begin
                transact(0, 8'h68, 0, 0, regs);
                if (regs[12+int'(next_input[0])]) begin
                    upload_started[next_input] = $time;
                    start_upload(next_input);
                    pending_upload = next_input;
                    next_input++;
                end
            end
            if (pending_output == -1) begin
                transact(0, 8'h68, 0, 0, regs);
                if (regs[4]) begin
                    pop_completion(retired);
                    fenced_at[retired] = $time;
                    start_capture(retired, 0);
                    pending_output = retired;
                end
            end
            if (dut.recovery_required[0]) $fatal(1, "native paced fixture encountered recovery");
        end
        if (completed_uploads != 12 || completed_downloads != 12 || pending_upload != -1 || ready != -1 || staged || pending_output != -1)
            $fatal(1, "native paced fixture left DMA or lease debt");
        transact(0, 8'h68, 0, 0, regs);
        if (regs[13:12] != 2'b11 || regs[6] || regs[4] || dut.dma_slot_block != 0)
            $fatal(1, "native paced fixture did not drain both slots");
        require_credits_idle();
        for (int seq=0; seq<12; seq++) begin
            if (upload_started[seq] < origin + seq*RELEASE_PERIOD || uploaded_at[seq] <= upload_started[seq] ||
                submitted_at[seq] < uploaded_at[seq] || fenced_at[seq] <= submitted_at[seq] || fetched_at[seq] <= fenced_at[seq])
                $fatal(1, "native paced stage ordering differs for sequence %0d",seq);
            $display("PCM_NATIVE_PACED sequence=%0d scheduled_release_ns=%0t upload_started_ns=%0t uploaded_ns=%0t submitted_ns=%0t fenced_ns=%0t host_complete_ns=%0t",
                     seq, origin+seq*RELEASE_PERIOD, upload_started[seq], uploaded_at[seq], submitted_at[seq], fenced_at[seq], fetched_at[seq]);
        end
        $display("PCM_NATIVE_PACED_PASS frames=12 drained_ns=%0t native_duplex=%d codec_and_dma=%d writer_credit_peak=%0d owner_credit_peak=%0d writer_pairs=%0d writer_responses=%0d",
                 $time, opposite_dma_seen, codec_upload_seen, writer_credit_peak, owner_credit_peak, writer_pairs, writer_responses);
        $fflush();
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
        for (int seq=0; seq<12; seq++) begin
            fd = $fopen($sformatf("%s/frame-%0d.prores",fixture_dir,seq), "rb");
            if (fd == 0) $fatal(1, "failed to open fixture input %d", seq);
            loaded = $fread(fixture_inputs,fd,seq*INPUT_STRIDE,input_bytes[seq]);
            $fclose(fd);
            if (loaded != input_bytes[seq]) $fatal(1, "wrong fixture input length %d/%d", loaded, input_bytes[seq]);
            fd = $fopen($sformatf("%s/frame-%0d.hevc",fixture_dir,seq), "rb");
            if (fd == 0) $fatal(1, "failed to open PCM oracle %d", seq);
            loaded = $fread(fixture_outputs,fd,seq*ORACLE_STRIDE,output_bytes[seq]);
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
        if (value != 32'h48530102) $fatal(1, "PCM two-slot mailbox capability changed");
        bar_read(32'h488, value);
        if (value != 2) $fatal(1, "PCM C2H burst capability changed");
        transact(0, 8'h02, 0, 0, value);
        if (value != 4) $fatal(1, "fit did not expose PCM persona 4");

        $display("AVC_DUPLEX_IDENTIFIED persona=4 ns=%0t", $time);
        $fflush();
        if ($test$plusargs("egress-write-fault")) begin
            run_native_write_fault();
            trace_transport();
            $fclose(capture_fd);
            $finish;
        end
        if ($test$plusargs("paced32")) begin
            run_paced_native();
            trace_transport();
            $fclose(capture_fd);
            $finish;
        end
        start_upload(0);
        fence_upload(0);
        stage_frame(0);
        transact(1, 8'h60, 1, 0, value);
        for (int seq=0; seq<12; seq++) begin
            if (seq < 5) begin
                // Wait for real AVC HD reading, then overlap next-parity
                // native H2C with the remaining AV1 work and C2H fetch.
                wait (dut.codec_region.codec.stage.source.active);
                stage_frame(seq+1);
                start_upload(seq+1);
                if (seq == 0) transact(1, 8'h60, 1, 1, value);
            end
            pop_completion(seq);
            if (seq == 0) stage_release_tag(seq, 0);
            start_capture(seq, 0);
            if (seq == 0) transact(1, 8'h64, 1, 1, value);
            fence_capture(seq);
            if (seq == 0) release_frame(seq, 1, 1);
            if (seq < 5) begin
                fence_upload(seq+1);
                stage_frame(seq+1);
                transact(1, 8'h60, 1, 0, value);
                if (seq == 0) begin
                    // The decoder's start pulse precedes its registered slot.
                    // Qualify the observed active descriptor after that edge.
                    repeat (64) @(negedge clk_125m);
                    if (!output_held_during_opposite_decode)
                        $fatal(1, "next decoder did not advance while the old fenced output lease stayed held");
                end
            end
            release_frame(seq, 0, 0);
        end
        if (completed_uploads != 12 || completed_downloads != 12 || !opposite_dma_seen || !codec_upload_seen ||
            !output_held_during_opposite_decode || dut.recovery_required[0])
            $fatal(1, "exact native transfers, opposite-parity overlap or independent codec ownership not observed");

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
        $display("HAWKEYE_AVC_NATIVE_DUPLEX_EXACT frames=12 read_tlps=%0d payload_posts=%0d transactions=%0d", reads_before, payload_posts, transactions);
        $finish;
    end

    initial begin : model_watchdog
        int limit_ns = 475000000;
        if ($value$plusargs("timeout-ns=%d",limit_ns) && limit_ns <= 0)
            $fatal(1, "timeout must be positive");
        #(limit_ns);
        $display("watchdog upload=%0d download=%0d read_tlps=%0d writes=%0d blocks=%b h2c=%d c2h=%d mailbox=%d",
                 upload_sequence, download_sequence, read_requests, payload_posts, dut.dma_slot_block,
                 dut.payload_dma.bulk_upload.upload_bar.state, dut.payload_dma.bulk_download.state, dut.mailbox_control.state);
        $fatal(1, "full native AVC→PCM board transport watchdog");
    end

    initial forever begin
        #1000000;
        if (verbose_model) begin
            $display("AVC_DUPLEX_PROGRESS ns=%0t reset=%b fit_n=%b hip_up=%b csr=%d upload=%d h2c=%d read_tlps=%d c2h=%d c2h_offset=%d dma_block=%b",
                     $time, reset, dut.fit_reset_n, dut.pcie.link_up, dut.mailbox_control.state, upload_sequence,
                     dut.payload_dma.bulk_upload.upload_bar.state, read_requests,
                     dut.payload_dma.bulk_download.state, download_next, dut.dma_slot_block);
            $fflush();
        end
    end
endmodule
