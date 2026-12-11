`timescale 1ns/1ps
module pcie_queued_prores_cdc_tb #(
    parameter int DECODER_LANES = 4,
    parameter int MAX_RX_REQUEST = 128,
    parameter int COMPLETION_BYTES = 64,
    parameter int READ_BURST_BEATS = 16,
    parameter int INPUT_WRITE_BURST_BEATS = 1,
    parameter int INPUT_READ_BURST_BEATS = 4,
    parameter bit DUAL_CODEC = 0,
    parameter bit PAIR_BATCHES = 0,
    parameter bit STRIPE_PAIRS = 0,
    parameter int STRIPE_FIFO_DEPTH = 512,
    parameter int REFERENCE_CONTEXTS = 1,
    parameter int READ_WINDOW = 1,
    parameter bit AV1_REPLAY = 0,
    parameter int AV1_REPLAY_FRAMES = 2,
    parameter bit QUALITY_DIAG = 0,
    parameter bit FIXED_AV1 = 0,
    parameter bit AVC_FULL = 0,
    parameter bit FULL_PICTURE = 0,
    parameter bit PARALLEL_TILES = 0,
    parameter bit WINDOW_MEMORY = 0,
    parameter bit PACKED_ROWS = 0,
    parameter bit DUAL_SOURCE = 0,
    parameter bit OVERLAP_INTER_PLANES = 0,
    parameter bit RETIME_WORD_DECODER = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit REUSE_BASE_SIGN_RECORD = 0,
    parameter int FULL_TILE_ADDRESS_WIDTH = 16,
    parameter int COEFF_BLOCK_SLOTS = 2,
    parameter int CODEC_CLOCK_KHZ = 200000,
    parameter int HOST_QUEUE_DEPTH = 2,
    parameter int RESULT_READ_BURST_BEATS = 1,
    parameter int PCM_CODEC = 0
);
    localparam int PACKED_BEAT_WIDTH = 288;
    localparam int FRAME_COUNT = FIXED_AV1 || AVC_FULL ? 3 : AV1_REPLAY ? AV1_REPLAY_FRAMES : 4;
    localparam real CODEC_MHZ = CODEC_CLOCK_KHZ / 1000.0;
    localparam int FRAME_READ_BEATS = FIXED_AV1 ? 4 : READ_BURST_BEATS;
    localparam int INPUT_BYTES = 4*1024*1024, RESULT_BYTES = PCM_CODEC != 0 ? 4*1024*1024 : 192*1024;
    localparam logic [63:0] FRAME_BASE = 64'h84000000;
    logic clk=0, reset=1, bme=1, memory_ready=1;
    logic codec_clk=0, memory_clk=0;
    always #2 clk=~clk;
    always #(500.0/CODEC_MHZ) codec_clk=~codec_clk;
    initial begin : measure_codec_clock
        realtime started, elapsed;
        @(posedge codec_clk);
        started = $realtime;
        repeat (7) @(posedge codec_clk);
        elapsed = $realtime - started;
        if (elapsed < 7000.0/CODEC_MHZ - 0.007001 || elapsed > 7000.0/CODEC_MHZ + 0.007001)
            $fatal(1, "Invalid %0.3f MHz codec clock: seven periods took %0.6f ns", CODEC_MHZ, elapsed);
        $display("PRORES_PIN_CLOCK_MEASURED periods=7 elapsed_ns=%0.3f", elapsed);
    end
    initial begin
        #0.25;
        forever #5 memory_clk=~memory_clk;
    end
    logic recovery_request=0, requester_link_reset=0;
    wire recovery_ack;
    logic [255:0] cq_data=0, rc_data=0;
    wire [255:0] cc_data, rq_data;
    logic [87:0] cq_user=0;
    wire [32:0] cc_user;
    wire [61:0] rq_user;
    logic [42:0] rc_user=0;
    logic [7:0] cq_keep=0;
    wire [7:0] cc_keep, rq_keep;
    logic cq_valid=0, cq_last=1, cc_ready=1, rc_valid=0;
    wire cq_ready, cc_valid, cc_last, rq_valid, rq_last, rq_ready;

    wire codec_reset, hevc_valid, hevc_ready, hevc_last, av1_valid, av1_ready, av1_last;
    wire codec_link_ready;
    wire codec_error, av1_keyframe;
    logic codec_needs_independent=AVC_FULL;
    wire codec_fence_valid, codec_fence_good, codec_fence_ready;
    wire core_fence_valid, core_fence_good, core_fence_ready;
    wire [PACKED_BEAT_WIDTH-1:0] hevc_data;
    localparam int RESULT_WIDTH = PCM_CODEC == 3 ? 17 : 8;
    wire [RESULT_WIDTH-1:0] av1_data;

    wire arvalid, awvalid, wvalid, rready, bready, wlast;
    wire arready, awready, wready;
    wire rvalid, bvalid, rlast;
    wire [63:0] araddr, awaddr;
    wire [7:0] arlen, awlen;
    wire [2:0] arsize, awsize;
    wire [1:0] arburst, awburst;
    wire [1:0] rresp=0, bresp=0;
    wire [255:0] rdata;
    wire [255:0] wdata;
    wire [31:0] wstrb;

    localparam logic [63:0] BASE = 64'h80000000;
    localparam logic [63:0] STRIDE = PCM_CODEC != 0 ? 64'h400000 : 64'h40000;
    localparam logic [31:0] INPUT_FORMAT = FIXED_AV1 ? 32'h31613470 : QUALITY_DIAG ? 32'h31647170 :
                                          AV1_REPLAY ? 32'h31727661 : 32'h66706369;
    pcie_queued_codec_transport #(
        .RESULT_WIDTH(RESULT_WIDTH),
        .CAPACITY_BEATS(RESULT_BYTES/32), .INPUT_BASE(BASE), .RESULT_BASE(BASE+2*INPUT_BYTES),
        .SLOT_STRIDE(STRIDE), .INPUT_CAPACITY_BEATS(INPUT_BYTES/32), .INPUT_SLOT_STRIDE(INPUT_BYTES),
        .INPUT_FOURCC(INPUT_FORMAT), .MAX_RX_REQUEST(MAX_RX_REQUEST), .READ_WINDOW(READ_WINDOW),
        .INPUT_WRITE_BURST_BEATS(INPUT_WRITE_BURST_BEATS),
        .INPUT_READ_BURST_BEATS(INPUT_READ_BURST_BEATS), .INPUT_WIDTH(PACKED_BEAT_WIDTH),
        .RETURN_RESULT_FENCE(AVC_FULL), .RX_FILL_SKID(AVC_FULL),
        .RESULT_READ_BURST_BEATS(RESULT_READ_BURST_BEATS)
    ) dut (.*);

    int cycles=0, hevc_packets=0, total_hevc_bytes=0, decoded_words=0, scaled_words=0;
    int inputs_at[FRAME_COUNT], fence_at[FRAME_COUNT], published_at[FRAME_COUNT], submitted_at[FRAME_COUNT];
    int published_count=0, submitted_count=0;
    int avc_commits=0;
    logic first_byte=1;
    wire decoded_accept, scaled_accept;
    wire core_reset, core_error, frame_drained;
    wire core_hevc_valid, core_hevc_ready, core_hevc_last;
    wire core_av1_valid, core_av1_ready, core_av1_last, core_av1_keyframe;
    wire [PACKED_BEAT_WIDTH-1:0] core_hevc_data;
    wire [RESULT_WIDTH-1:0] core_av1_data;

    wire f_arvalid, f_arready, f_rready, f_awvalid, f_awready, f_wvalid, f_wready, f_wlast, f_bvalid, f_bready;
    wire f_rvalid, f_rlast;
    wire [63:0] f_araddr, f_awaddr;
    wire [7:0] f_arlen, f_awlen;
    wire [255:0] f_rdata, f_wdata;
    wire [31:0] f_wstrb;

    codec_clock_bridge #(.RESULT_WIDTH(RESULT_WIDTH), .WAIT_MEMORY_DRAIN(FIXED_AV1 || AVC_FULL), .INPUT_WIDTH(PACKED_BEAT_WIDTH),
                         .RETURN_RESULT_FENCE(AVC_FULL)) cdc (
        .pcie_clk(clk), .pcie_reset(reset), .pcie_flush(codec_reset),
        .pcie_online(codec_link_ready), .pcie_codec_error(codec_error),
        .pcie_hevc_valid(hevc_valid), .pcie_hevc_ready(hevc_ready),
        .pcie_hevc_data(hevc_data), .pcie_hevc_last(hevc_last),
        .pcie_av1_valid(av1_valid), .pcie_av1_ready(av1_ready),
        .pcie_av1_data(av1_data), .pcie_av1_last(av1_last), .pcie_av1_keyframe(av1_keyframe),
        .codec_clk, .codec_clock_reset(reset), .codec_reset(core_reset), .codec_error(core_error),
        .codec_memory_drained(frame_drained),
        .codec_hevc_valid(core_hevc_valid), .codec_hevc_ready(core_hevc_ready),
        .codec_hevc_data(core_hevc_data), .codec_hevc_last(core_hevc_last),
        .codec_av1_valid(core_av1_valid), .codec_av1_ready(core_av1_ready),
        .codec_av1_data(core_av1_data), .codec_av1_last(core_av1_last), .codec_av1_keyframe(core_av1_keyframe),
        .pcie_fence_valid(codec_fence_valid), .pcie_fence_good(codec_fence_good), .pcie_fence_ready(codec_fence_ready),
        .codec_fence_valid(core_fence_valid), .codec_fence_good(core_fence_good), .codec_fence_ready(core_fence_ready)
    );

    wire write_wait, read_wait, primary_ref, parallel_ref;
    int stripe_blocked_cycles=0, stripe_peer_ready_cycles=0;
    if (FIXED_AV1) begin : fixed_av1_codec
        prores_av1_fixed_axi #(.FULL_PICTURE(FULL_PICTURE), .PARALLEL_TILES(PARALLEL_TILES),
            .WINDOW_MEMORY(WINDOW_MEMORY), .PACKED_ROWS(PACKED_ROWS), .DUAL_SOURCE(DUAL_SOURCE),
            .FULL_TILE_ADDRESS_WIDTH(FULL_TILE_ADDRESS_WIDTH), .OVERLAP_INTER_PLANES(OVERLAP_INTER_PLANES),
            .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
            .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT),
            .REUSE_BASE_SIGN_RECORD(REUSE_BASE_SIGN_RECORD), .RETIME_WORD_DECODER(RETIME_WORD_DECODER),
            .COEFF_BLOCK_SLOTS(COEFF_BLOCK_SLOTS)) codec (
            .clk(codec_clk), .reset, .soft_reset(core_reset), .soft_reset_done(frame_drained),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(core_error),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen), .arsize(), .arburst(),
            .rvalid(f_rvalid), .rready(f_rready), .rdata(f_rdata), .rresp, .rlast(f_rlast),
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awlen(f_awlen), .awsize(), .awburst(),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb), .wlast(f_wlast),
            .bvalid(f_bvalid), .bready(f_bready), .bresp
        );
        initial $display("AV1_BACKEND_CONFIGURATION parallel_tiles=%0d window_memory=%0d packed_rows=%0d dual_source=%0d inter_plane_overlap=%0d full_tile_address_width=%0d no_flush_fast_path=%0d retire_no_flush_at_commit=%0d reuse_base_sign_record=%0d",
                         PARALLEL_TILES, WINDOW_MEMORY, PACKED_ROWS, DUAL_SOURCE, OVERLAP_INTER_PLANES,
                         FULL_TILE_ADDRESS_WIDTH, NO_FLUSH_FAST_PATH, RETIRE_NO_FLUSH_AT_COMMIT, REUSE_BASE_SIGN_RECORD);
        initial $display("AV1_COEFFICIENT_QUEUE_CONFIGURATION slots=%0d", COEFF_BLOCK_SLOTS);
        if (OVERLAP_INTER_PLANES) begin : inter_plane_profile
            int active_cycles = 0, transform_cycles = 0, frame = 0;
            always @(posedge codec_clk) begin
                if (reset || core_reset) begin
                    active_cycles <= 0;
                    transform_cycles <= 0;
                    frame <= 0;
                end else if (codec.result_valid) begin
                    $display("AV1_INTER_PLANE_PROFILE frame=%0d workers_overlap=%0d transform_overlap=%0d",
                             frame, active_cycles, transform_cycles);
                    if ((frame == 0 && active_cycles != 0) || (frame != 0 && active_cycles == 0))
                        $fatal(1, "Unexpected inter-plane scheduling overlap");
                    active_cycles <= 0;
                    transform_cycles <= 0;
                    frame <= frame+1;
                end else begin
                    if (codec.codec.transforms[0].worker.state != 0 && codec.codec.transforms[1].worker.state != 0)
                        active_cycles <= active_cycles+1;
                    if (!codec.codec.transforms[0].worker.reconstruct.in_ready &&
                        !codec.codec.transforms[1].worker.reconstruct.in_ready)
                        transform_cycles <= transform_cycles+1;
                end
            end
        end
        if (DUAL_SOURCE) begin : dual_profile
            int picture, pixel_overlap, packet_overlap, block_cycles;
            bit encode_active;
            always @(posedge codec_clk) begin
                if (reset || core_reset) begin
                    picture = 0;
                    pixel_overlap = 0;
                    packet_overlap = 0;
                    block_cycles = 0;
                    encode_active = 0;
                end else begin
                    if (codec.source_valid && codec.source_ready) begin
                        if (encode_active || codec.prepared_source_base !=
                            (picture[0] ? FRAME_BASE + 64'hc00000 : FRAME_BASE))
                            $fatal(1, "unexpected AV1 source ownership at frame %0d", picture);
                        encode_active = 1;
                        pixel_overlap = 0;
                        packet_overlap = 0;
                        block_cycles = 0;
                    end
                    if (encode_active) begin
                        block_cycles++;
                        pixel_overlap += int'(codec.pixel_valid && codec.pixel_ready);
                        packet_overlap += int'(core_hevc_valid && core_hevc_ready);
                    end
                    if (codec.result_valid) begin
                        if (!encode_active || !codec.result_good)
                            $fatal(1, "unexpected AV1 result without a fenced source");
                        $display("AV1_DUAL_SOURCE frame=%0d encode_cycles=%0d overlapping_pixel_words=%0d overlapping_packet_beats=%0d",
                                 picture, block_cycles, pixel_overlap, packet_overlap);
                        if (picture < FRAME_COUNT-1 && (pixel_overlap == 0 || packet_overlap == 0))
                            $fatal(1, "two queued AV1 jobs did not overlap");
                        picture++;
                        encode_active = 0;
                    end
                end
            end
        end else begin : serial_profile
            // Passive observations. The stage counters can overlap within a cycle.
            always @(posedge codec_clk) begin : codec_profile
                int frame, cycles, ingest, read_wait, write_wait, luma_transform, chroma_transform;
                int left_entropy, right_entropy, output_wait;
                bit measuring;
                if (reset || core_reset) begin
                    measuring = 0;
                    frame = 0;
                end else begin
                    if (!measuring && core_hevc_valid && core_hevc_ready) begin
                        measuring = 1;
                        cycles = 0;
                        ingest = 0;
                        read_wait = 0;
                        write_wait = 0;
                        luma_transform = 0;
                        chroma_transform = 0;
                        left_entropy = 0;
                        right_entropy = 0;
                        output_wait = 0;
                    end
                    if (measuring) begin
                        cycles++;
                        ingest += int'(codec.capture_open);
                        read_wait += int'(codec.codec.read_valid ||
                                          (codec.codec.response_ready && !codec.codec.response_valid));
                        write_wait += int'(codec.write_valid && !codec.write_ready);
                        luma_transform += int'(!codec.codec.transforms[0].worker.reconstruct.in_ready);
                        chroma_transform += int'(!codec.codec.transforms[1].worker.reconstruct.in_ready);
                        left_entropy += int'(codec.codec.tiles[0].syntax.entropy.lane.active &&
                                            !codec.codec.tiles[0].syntax.entropy.lane.writer_ready);
                        right_entropy += int'(codec.codec.tiles[1].syntax.entropy.lane.active &&
                                             !codec.codec.tiles[1].syntax.entropy.lane.writer_ready);
                        output_wait += int'(core_av1_valid && !core_av1_ready);
                        if (codec.result_valid) begin
                            $display("AV1_CODEC_PROFILE frame=%0d cycles=%0d ingest=%0d word_read=%0d write_wait=%0d luma_transform=%0d chroma_transform=%0d left_entropy_busy=%0d right_entropy_busy=%0d output_wait=%0d",
                                     frame,cycles,ingest,read_wait,write_wait,luma_transform,chroma_transform,
                                     left_entropy,right_entropy,output_wait);
                            frame++;
                            measuring = 0;
                        end
                    end
                end
            end
        end
    end else if (AVC_FULL && PCM_CODEC == 1) begin : avc_pcm_codec
        prores_avc_full_pcm_axi codec (
            .clk(codec_clk), .reset, .soft_reset(core_reset), .soft_reset_done(frame_drained),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(core_error),
            .output_fence_valid(core_fence_valid), .output_fence_good(core_fence_good),
            .output_fence_ready(core_fence_ready),
            .arsize(), .arburst(), .awsize(), .awburst(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen),
            .rvalid(f_rvalid), .rready(f_rready), .rdata(f_rdata), .rresp(2'b00), .rlast(f_rlast),
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awlen(f_awlen),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb), .wlast(f_wlast),
            .bvalid(f_bvalid), .bready(f_bready), .bresp(2'b00)
        );
    end else if (AVC_FULL && PCM_CODEC == 3) begin : hevc_pcm_wide_codec
        prores_hevc_full_pcm_wide_axi codec (
            .clk(codec_clk), .reset, .soft_reset(core_reset), .soft_reset_done(frame_drained),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(core_error),
            .output_fence_valid(core_fence_valid), .output_fence_good(core_fence_good),
            .output_fence_ready(core_fence_ready),
            .arsize(), .arburst(), .awsize(), .awburst(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen),
            .rvalid(f_rvalid), .rready(f_rready), .rdata(f_rdata), .rresp(2'b00), .rlast(f_rlast),
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awlen(f_awlen),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb), .wlast(f_wlast),
            .bvalid(f_bvalid), .bready(f_bready), .bresp(2'b00)
        );
    end else if (AVC_FULL && PCM_CODEC == 2) begin : hevc_pcm_codec
        prores_hevc_full_pcm_axi codec (
            .clk(codec_clk), .reset, .soft_reset(core_reset), .soft_reset_done(frame_drained),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(core_error),
            .output_fence_valid(core_fence_valid), .output_fence_good(core_fence_good),
            .output_fence_ready(core_fence_ready),
            .arsize(), .arburst(), .awsize(), .awburst(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen),
            .rvalid(f_rvalid), .rready(f_rready), .rdata(f_rdata), .rresp(2'b00), .rlast(f_rlast),
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awlen(f_awlen),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb), .wlast(f_wlast),
            .bvalid(f_bvalid), .bready(f_bready), .bresp(2'b00)
        );
    end else if (AVC_FULL) begin : full_avc_codec
        prores_avc_full_intra_axi codec (
            .clk(codec_clk), .reset, .soft_reset(core_reset), .soft_reset_done(frame_drained),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(core_error),
            .output_fence_valid(core_fence_valid), .output_fence_good(core_fence_good),
            .output_fence_ready(core_fence_ready),
            .arsize(), .arburst(), .awsize(), .awburst(),
            .arvalid(f_arvalid), .arready(f_arready), .araddr(f_araddr), .arlen(f_arlen),
            .rvalid(f_rvalid), .rready(f_rready), .rdata(f_rdata), .rresp(2'b00), .rlast(f_rlast),
            .awvalid(f_awvalid), .awready(f_awready), .awaddr(f_awaddr), .awlen(f_awlen),
            .wvalid(f_wvalid), .wready(f_wready), .wdata(f_wdata), .wstrb(f_wstrb), .wlast(f_wlast),
            .bvalid(f_bvalid), .bready(f_bready), .bresp(2'b00)
        );
    end else if (QUALITY_DIAG) begin : quality_codec
        prores_quality_diagnostic codec (
            .clk(codec_clk), .reset(core_reset),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .stream_error(core_error)
        );
    end else if (AV1_REPLAY) begin : av1_codec
        av1_backend_replay codec (
            .clk(codec_clk), .reset(core_reset),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .stream_error(core_error)
        );
    end else if (STRIPE_PAIRS) begin : striped_codecs
        prores_transcode_stripe_striped #(
            .DECODER_LANES(DECODER_LANES), .INPUT_FIFO_DEPTH(STRIPE_FIFO_DEPTH),
            .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS)
        ) codec (
            .clk(codec_clk), .reset(core_reset),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .stream_error(core_error)
        );
        always @(posedge codec_clk) if (!core_reset && core_hevc_valid && !core_hevc_ready &&
                                        !codec.fifo_ready[codec.selected]) begin
            stripe_blocked_cycles <= stripe_blocked_cycles+1;
            if (codec.fifo_ready[!codec.selected])
                stripe_peer_ready_cycles <= stripe_peer_ready_cycles+1;
        end
    end else if (DUAL_CODEC) begin : two_codecs
        prores_transcode_stripe_interleaved #(
            .DECODER_LANES(DECODER_LANES), .PAIR_BATCHES(PAIR_BATCHES)
        ) codec (
            .clk(codec_clk), .reset(core_reset),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .stream_error(core_error)
        );
    end else begin : one_codec
        prores_transcode_stripe_packed #(.DECODER_LANES(DECODER_LANES)) codec (
            .clk(codec_clk), .reset(core_reset),
            .in_valid(core_hevc_valid), .in_ready(core_hevc_ready), .in_last(core_hevc_last), .in_data(core_hevc_data),
            .byte_valid(core_av1_valid), .byte_ready(core_av1_ready), .byte_last(core_av1_last), .byte_data(core_av1_data),
            .keyframe(core_av1_keyframe), .error(), .frame_rejected(), .stream_error(core_error)
        );
    end
    if (!FIXED_AV1 && !AVC_FULL) begin : no_frame_bus
        assign {f_arvalid, f_rready, f_awvalid, f_wvalid, f_wlast, f_bready} = '0;
        assign {f_araddr, f_awaddr, f_arlen, f_awlen, f_wdata, f_wstrb} = '0;
        assign frame_drained = 1'b1;
    end
    assign {write_wait, read_wait, primary_ref, parallel_ref, decoded_accept, scaled_accept} = '0;

    int reserved_slots, contested_slots, mixed_client_slots;
    int packet_read_beats, packet_write_beats, frame_read_beats, frame_write_beats;
    int frame_ar_requests=0, frame_aw_requests=0;
    int frame_word_write_stalls=0, frame_word_read_stalls=0, frame_bus_wait_cycles=0;
    int primary_boundary_requests=0, parallel_boundary_requests=0;
    queued_shared_ddr_model #(.FRAME_BASE(FRAME_BASE), .PACKET_BYTES((PCM_CODEC != 0 ? 16 : 9)*1024*1024),
                              .INPUT_WRITE_BURST_BEATS(INPUT_WRITE_BURST_BEATS),
                              .FRAME_READ_CREDITS(WINDOW_MEMORY ? 4 : 1),
                              .FRAME_WRITE_BURST_BEATS(WINDOW_MEMORY ? 4 : 1)) memory (
        .reset, .memory_clk, .client_clk({codec_clk,clk}),
        .arvalid({f_arvalid,arvalid}), .arready({f_arready,arready}), .araddr({f_araddr,araddr}), .arlen({f_arlen,arlen}),
        .rvalid({f_rvalid,rvalid}), .rready({f_rready,rready}), .rdata({f_rdata,rdata}), .rlast({f_rlast,rlast}),
        .awvalid({f_awvalid,awvalid}), .awready({f_awready,awready}), .awaddr({f_awaddr,awaddr}), .awlen({f_awlen,awlen}),
        .wvalid({f_wvalid,wvalid}), .wready({f_wready,wready}), .wdata({f_wdata,wdata}), .wstrb({f_wstrb,wstrb}),
        .wlast({f_wlast,wlast}), .bvalid({f_bvalid,bvalid}), .bready({f_bready,bready}),
        .reserved_slots, .contested_slots, .mixed_client_slots,
        .packet_read_beats, .packet_write_beats, .frame_read_beats, .frame_write_beats
    );

    always @(posedge clk) begin
        cycles <= cycles+1;
        if (!reset) begin
            if ((codec_reset || codec_error) && !$test$plusargs("cold_link") && !$test$plusargs("abort_pending_result"))
                $fatal(1,"codec aborted during normal fixture");
            if (dut.submit_valid && dut.submit_ready) begin
                $display("QUEUED_CDC_SUBMIT tick=%0d tag=%h bytes=%0d capacity=%0d",
                         cycles,dut.submit_tag,dut.submit_bytes,dut.submit_capacity);
                submitted_at[submitted_count] <= cycles;
                submitted_count <= submitted_count+1;
            end
            if (dut.codec_done && dut.codec_done_ready)
                $display("QUEUED_CDC_STORE tick=%0d slot=%d bytes=%0d capacity=%0d store=%0d status=%0d scheduler_valid_length=%b",
                         cycles,dut.codec_done_slot,dut.codec_result_bytes,dut.slot_capacity[dut.codec_done_slot],
                         dut.codec_store_status,dut.codec_status,dut.scheduler.valid_result_length);
            if (dut.output_done && dut.output_done_ready)
                $display("QUEUED_CDC_FENCE tick=%0d slot=%d status=%0d transferred=%0d",
                         cycles,dut.output_done_slot,dut.output_status,dut.tx_transferred_bytes);
            if (dut.result_valid && dut.result_ready) begin
                $display("QUEUED_CDC_CQ tick=%0d slot=%d tag=%h status=%0d",
                         cycles,dut.result_slot,dut.result_tag,dut.result_status);
                $display("QUEUED_CDC_DEMAND aw=%0d ar=%0d writes=%0d reads=%0d word_write_wait=%0d word_read_wait=%0d r_bus_wait=%0d primary_refs=%0d parallel_refs=%0d",
                         frame_aw_requests,frame_ar_requests,frame_write_beats,frame_read_beats,
                         frame_word_write_stalls,frame_word_read_stalls,frame_bus_wait_cycles,
                         primary_boundary_requests,parallel_boundary_requests);
                published_at[published_count] <= cycles;
                published_count <= published_count+1;
            end
        end
    end

    always @(posedge codec_clk) if (!reset) begin
        if (AVC_FULL && core_fence_valid && core_fence_ready) begin
            if (!core_fence_good) $fatal(1, "AVC result writer reported a failed fence");
            avc_commits <= avc_commits + 1;
        end
        if (core_hevc_valid && core_hevc_ready) begin
            if (first_byte) inputs_at[hevc_packets] <= cycles;
            first_byte <= core_hevc_last;
            if (core_hevc_last) hevc_packets <= hevc_packets+1;
            total_hevc_bytes <= total_hevc_bytes + $countones(core_hevc_data[287:256]);
        end
        if (decoded_accept) decoded_words <= decoded_words+1;
        if (scaled_accept) scaled_words <= scaled_words+1;
        if (f_arvalid && f_arready) begin
            if (AVC_FULL ? (!(f_arlen inside {8'd11, 8'd13, 8'd15}) ||
                           f_araddr[4:0] != 0 || int'(f_araddr[11:0]) + 32 * (int'(f_arlen) + 1) > 4096) :
                ((WINDOW_MEMORY && !(f_arlen inside {8'd1, 8'd3})) ||
                 (!WINDOW_MEMORY && f_arlen != 8'(FRAME_READ_BEATS - 1)) ||
                 f_araddr % (32 * (int'(f_arlen) + 1)) != 0))
                $fatal(1, "invalid frame-store refill arlen=%0d addr=%h", f_arlen, f_araddr);
            frame_ar_requests <= frame_ar_requests+1;
        end
        if (f_awvalid && f_awready) frame_aw_requests <= frame_aw_requests+1;
        if (write_wait) frame_word_write_stalls <= frame_word_write_stalls+1;
        if (read_wait) frame_word_read_stalls <= frame_word_read_stalls+1;
        if (f_rready && !f_rvalid) frame_bus_wait_cycles <= frame_bus_wait_cycles+1;
        if (primary_ref) primary_boundary_requests <= primary_boundary_requests+1;
        if (parallel_ref) parallel_boundary_requests <= parallel_boundary_requests+1;
    end

    int fixture_in[FRAME_COUNT], fixture_out[FRAME_COUNT], fixture_key[FRAME_COUNT];
    // Model host latency per request and split each completion at RCB
    // boundaries. A second modelled tag can mature while another fills RC.
    byte unsigned host_memory[0:FRAME_COUNT*(INPUT_BYTES+STRIDE)+1024*1024-1];
    int host_reads=0, host_writes=0, host_fences=0, write_host_addr;
    int host_rc_extra_cycles=0, eligible_tick;
    int read_address, read_left, part_left, active_slot, latest_rq;
    int queued_address[READ_WINDOW], queued_bytes[READ_WINDOW];
    int queued_slot[READ_WINDOW], queued_tick[READ_WINDOW];
    bit [READ_WINDOW-1:0] queued_tags=0;
    logic [7:0] reply_tag;
    int peak_queued_tags=0;
    bit has_write=0, pending_read=0, first_beat=0;
    bit rc_is_first=0, rc_is_terminal=0, rc_starts_fragment=0;
    int request_count[FRAME_COUNT]='{default:0}, response_count[FRAME_COUNT]='{default:0};
    int terminal_count[FRAME_COUNT]='{default:0}, fragment_count[FRAME_COUNT]='{default:0};
    int padded_read_bytes[FRAME_COUNT]='{default:0};
    int first_rq_tick[FRAME_COUNT]='{default:0}, dma_end_tick[FRAME_COUNT]='{default:0};
    int first_rc_min[FRAME_COUNT]='{default:0}, first_rc_max[FRAME_COUNT]='{default:0};
    longint first_rc_sum[FRAME_COUNT]='{default:0};
    logic [127:0] first_half;

    assign rq_ready = cycles % 3 != 0 && (READ_WINDOW > 1 || (!rc_valid && !pending_read));

    always @(posedge clk) if (!reset) begin
        rc_valid <= 0;
        rc_is_first <= 0;
        rc_is_terminal <= 0;
        rc_starts_fragment <= 0;
        if (READ_WINDOW > 1) begin
            if ($countones(queued_tags) > peak_queued_tags) peak_queued_tags <= $countones(queued_tags);
            if (!pending_read) begin
                int selected;
                selected = -1;
                for (int tag_index = 0; tag_index < READ_WINDOW; tag_index++)
                    if (queued_tags[tag_index] && cycles >= queued_tick[tag_index] + host_rc_extra_cycles &&
                        (selected < 0 || queued_tick[tag_index] < queued_tick[selected]))
                        selected = tag_index;
                if (selected >= 0) begin
                    queued_tags[selected] <= 0;
                    active_slot <= queued_slot[selected];
                    latest_rq <= queued_tick[selected];
                    read_address <= queued_address[selected];
                    read_left <= queued_bytes[selected];
                    reply_tag <= 8'(selected);
                    part_left <= 0;
                    eligible_tick <= cycles;
                    pending_read <= 1;
                    first_beat <= 1;
                end
            end
        end
        if (dut.rx_done_valid) begin
            if (dut.rx_done_slot != active_slot[0])
                $fatal(1,"DMA completed the wrong physical slot for picture %0d", active_slot);
            dma_end_tick[active_slot] <= cycles;
        end
        if (rc_valid && rc_is_first) begin
            int delay_ticks;
            delay_ticks = cycles - latest_rq;
            if (!response_count[active_slot] || delay_ticks < first_rc_min[active_slot])
                first_rc_min[active_slot] <= delay_ticks;
            if (delay_ticks > first_rc_max[active_slot]) first_rc_max[active_slot] <= delay_ticks;
            response_count[active_slot] <= response_count[active_slot] + 1;
            first_rc_sum[active_slot] <= first_rc_sum[active_slot] + longint'(delay_ticks);
        end
        if (rc_valid && rc_is_terminal) terminal_count[active_slot] <= terminal_count[active_slot] + 1;
        if (rc_valid && rc_starts_fragment) fragment_count[active_slot] <= fragment_count[active_slot] + 1;

        if (pending_read && cycles >= eligible_tick) begin
            logic [255:0] payload;
            logic [42:0] sideband;
            int fragment_left, first_byte, count;
            payload = 0;
            sideband = 0;
            first_byte = 0;
            fragment_left = part_left;
            if (part_left == 0) begin
                fragment_left = COMPLETION_BYTES - read_address % COMPLETION_BYTES;
                if (fragment_left > read_left) fragment_left = read_left;
                payload[11:0] = 12'(read_address);
                payload[28:16] = 13'(read_left);
                payload[30] = fragment_left == read_left;
                payload[42:32] = 11'(fragment_left / 4);
                payload[71:64] = READ_WINDOW == 1 ? 8'(host_reads) : reply_tag;
                sideband[32] = 1;
                first_byte = 12;
                rc_starts_fragment <= 1;
                rc_is_first <= first_beat;
            end
            count = 32 - first_byte;
            if (count > fragment_left) count = fragment_left;
            for (int lane=0; lane<32; lane++) begin
                if (lane >= first_byte && lane < first_byte + count) begin
                    payload[8*lane +: 8] = host_memory[read_address + lane - first_byte];
                    sideband[lane] = 1;
                end
            end
            if (count == fragment_left) begin
                sideband[34] = 1;
                sideband[37:35] = 3'((first_byte + count) / 4 - 1);
            end
            read_address <= read_address + count;
            read_left <= read_left - count;
            part_left <= fragment_left - count;
            first_beat <= 0;
            if (count == read_left) begin
                rc_is_terminal <= 1;
                pending_read <= 0;
            end
            rc_data <= payload;
            rc_user <= sideband;
            rc_valid <= 1;
        end

        if (rq_valid && rq_ready) begin
            if (has_write) begin
                check(rq_last && rq_keep == 8'h0f,"invalid PCIe write tail");
                for (int i=0; i<16; i++) begin
                    host_memory[write_host_addr+i] <= first_half[8*i +: 8];
                    host_memory[write_host_addr+16+i] <= rq_data[8*i +: 8];
                end
                has_write <= 0;
            end else if (rq_data[78:75] == 1) begin
                check(!rq_last && rq_keep == 8'hff,"invalid PCIe write request");
                first_half <= rq_data[255:128];
                write_host_addr <= 32'(rq_data[63:0]);
                has_write <= 1;
                host_writes <= host_writes+1;
            end else if (rq_data[74:64] >= 8 && rq_data[74:64] <= MAX_RX_REQUEST/4) begin
                int address, length, slot;
                address = 32'(rq_data[63:0]);
                length = int'(rq_data[74:64])*4;
                slot = (address - source_dma(0)) / INPUT_BYTES;
                check(rq_last && rq_keep == 8'h0f && rq_user[7:0] == 8'hff &&
                      address % 4096 + length <= 4096 && address % MAX_RX_REQUEST + length <= MAX_RX_REQUEST &&
                      address == source_dma(slot) + padded_read_bytes[slot] &&
                      padded_read_bytes[slot] + length <= ((fixture_in[slot]+31)/32)*32,
                      "invalid or reordered host read");
                request_count[slot] <= request_count[slot] + 1;
                padded_read_bytes[slot] <= padded_read_bytes[slot] + length;
                if (!request_count[slot]) first_rq_tick[slot] <= cycles;
                host_reads <= host_reads+1;
                if (READ_WINDOW == 1) begin
                    eligible_tick <= cycles + host_rc_extra_cycles;
                    latest_rq <= cycles;
                    active_slot <= slot;
                    read_address <= address;
                    read_left <= length;
                    part_left <= 0;
                    pending_read <= 1;
                    first_beat <= 1;
                end else begin
                    int tag_index;
                    tag_index = int'(rq_data[103:96]);
                    check(tag_index < READ_WINDOW && !queued_tags[tag_index] &&
                          (!pending_read || tag_index != int'(reply_tag)), "requester reused a live tag");
                    queued_address[tag_index] <= address;
                    queued_bytes[tag_index] <= length;
                    queued_slot[tag_index] <= slot;
                    queued_tick[tag_index] <= cycles;
                    queued_tags[tag_index] <= 1;
                end
            end else begin
                check(rq_data[74:64] == 1 && rq_user[7:0] == 8'h0f &&
                      rq_data[63:0] == 64'(write_host_addr),"invalid PCIe readback fence");
                fence_at[host_fences] <= cycles;
                host_fences <= host_fences+1;
                rc_data <= 0;
                rc_data[11:0] <= 12'(write_host_addr);
                rc_data[28:16] <= 13'd4;
                rc_data[30] <= 1;
                rc_data[42:32] <= 11'd1;
                rc_data[71:64] <= rq_data[103:96];
                for (int i=0; i<4; i++) rc_data[96+8*i +: 8] <= host_memory[write_host_addr+i];
                rc_user <= 43'h01d_0000_f000;
                rc_valid <= 1;
            end
        end
    end

    task automatic check(input bit condition, input string message);
        if (!condition) $fatal(1,"cycle %0d %s",cycles,message);
    endtask

    task automatic cq(input int address, input bit write_request, input int payload, output int response);
        localparam logic [9:0] PROBE_TAG = 10'h32b;
        localparam logic [15:0] PROBE_REQUESTER = 16'h0410;
        bit cold_probe;
        cold_probe = $test$plusargs("cold_link");
        @(negedge clk);
        cq_data=0;
        cq_data[63:0]=(cold_probe ? 64'hdcd00000 : 64'd0) + 64'(address);
        cq_data[74:64]=1;
        cq_data[78:75]=4'(write_request);
        cq_data[159:128]=payload;
        if (cold_probe) begin
            cq_data[95:80]=PROBE_REQUESTER;
            {cq_data[127],cq_data[79],cq_data[103:96]}=PROBE_TAG;
        end
        cq_user[3:0]=4'hf;
        cq_user[40]=1;
        cq_keep=write_request ? 8'h1f : 8'h0f;
        cq_valid=1;
        do @(posedge clk); while (!cq_ready);
        @(negedge clk); cq_valid=0;
        if (!write_request) begin
            wait (cc_valid);
            #1 check(cc_keep == 8'h0f && cc_last && cc_data[45:43] == 0, "invalid BAR CC");
            if (cold_probe)
                check({cc_data[47],cc_data[31],cc_data[71:64]} == PROBE_TAG &&
                      cc_data[63:48] == PROBE_REQUESTER, "cold BAR CC lost tag or requester ID");
            response=32'(cc_data[127:96]);
        end
    endtask

    task automatic wr(input int address, input int value);
        int unused;
        cq(address,1,value,unused);
    endtask

    task automatic rd(input int address, input int expected);
        int word_value;
        cq(address,0,0,word_value);
        check(word_value == expected,$sformatf("BAR %x expected %x got %x",address,expected,word_value));
    endtask

    task automatic stage(input int seq_number, epoch, byte_length, source, destination, tag_value,
                         input int capacity=256);
        int offset;
        offset = seq_number[0] ? 'h80 : 'h40;
        wr(offset,seq_number); wr(offset+4,epoch); wr(offset+8,tag_value);
        wr(offset+12,byte_length); wr(offset+16,capacity);
        wr(offset+20,source); wr(offset+24,0);
        wr(offset+28,destination); wr(offset+32,0);
        wr(offset+36,tag_value*111); wr(offset+40,'hcafef00d); wr(offset+44,0);
        wr('h10,seq_number+1);
    endtask

    task automatic wait_count(input int expected);
        int current;
        do begin
            repeat (512) @(negedge clk);
            cq('h14,0,0,current);
        end while (current < expected);
    endtask

    string reference;
    function automatic int source_dma(input int n);
        return 'h20000 + n*INPUT_BYTES;
    endfunction
    function automatic int result_dma(input int n);
        return 'h100000 + FRAME_COUNT*INPUT_BYTES + n*int'(STRIDE);
    endfunction
    function automatic int tag(input int n);
        return 'h69000321+17*n;
    endfunction
    task automatic start(input int n);
        stage(n,0,fixture_in[n],source_dma(n),result_dma(n),tag(n),RESULT_BYTES);
    endtask

    int fixture_file, stats_file, output_file, count, ignored, boot_status, max_interval=0;
    int input_total=0, output_total=0;
    string row;
    initial begin
        if (!$value$plusargs("ref=%s",reference)) $fatal(1,"missing +ref=…");
        $display("QUEUED_CDC_CONFIGURATION av1_replay=%0d lanes=%0d read_burst_beats=%0d",
                 AV1_REPLAY,DECODER_LANES,READ_BURST_BEATS);
        $display("QUEUED_CDC_CLOCK codec_mhz=%0.3f pcie_mhz=250 host_queue_depth=%0d",
                 CODEC_MHZ,HOST_QUEUE_DEPTH);
        if (!(HOST_QUEUE_DEPTH inside {1,2}) || CODEC_CLOCK_KHZ <= 0)
            $fatal(1,"Unsupported host queue depth or codec clock");
        if ($value$plusargs("host_rc_extra_cycles=%d",host_rc_extra_cycles) &&
            (host_rc_extra_cycles < 0 || host_rc_extra_cycles > 1024))
            $fatal(1,"invalid modeled PCIe read response latency");
        $display("PRORES_PCIE_RX_TIMING clock_mhz=250 request_cap=%0d completion_bytes=%0d extra_cycles=%0d",
                 MAX_RX_REQUEST, COMPLETION_BYTES, host_rc_extra_cycles);
        stats_file=$fopen({reference,"/frames.csv"},"r");
        if (stats_file == 0 || $fgets(row,stats_file) == 0) $fatal(1,"missing fixture stats");
        for (int i=0; i<FRAME_COUNT; i++) begin
            count=$fscanf(stats_file,"%d,%d,%d,%d,%d,%d,%d",ignored,fixture_in[i],fixture_out[i],ignored,fixture_key[i],ignored,ignored);
            if (count != 7) $fatal(1,"missing fixture row %0d",i);
            check(fixture_in[i]>0 && fixture_in[i]<=INPUT_BYTES && fixture_out[i]>0 &&
                  fixture_out[i]<=RESULT_BYTES,"fixture exceeds slot limits");
            if (AV1_REPLAY || QUALITY_DIAG || FIXED_AV1 || AVC_FULL)
                fixture_file=$fopen($sformatf("%s/input-%0d.bin",reference,i),"rb");
            else
                fixture_file=$fopen($sformatf("%s/fixture/packet-%02d.icpf",reference,i),"rb");
            if (fixture_file == 0) $fatal(1,"missing source AU %0d",i);
            count=$fread(host_memory,fixture_file,source_dma(i),fixture_in[i]);
            if (count != fixture_in[i]) $fatal(1,"short source AU %0d",i);
            $fclose(fixture_file);
            host_memory[result_dma(i)+((fixture_out[i]+31)/32)*32]=8'h71;
            input_total+=fixture_in[i];
            output_total+=fixture_out[i];
        end
        $fclose(stats_file);
        output_file=$fopen(PCM_CODEC >= 2 ? "native-pins.hevc" : AVC_FULL ? "native-pins.h264" :
                           QUALITY_DIAG ? "native-pins.dat" : "native-pins.obu","wb");
        if (output_file == 0) $fatal(1,"missing capture output");

        repeat (32) @(negedge clk);
        reset=0;
        rd(0,'h53435003);
        rd('h04,2);
        rd('h20,RESULT_BYTES);
        rd('h24,INPUT_BYTES == RESULT_BYTES ? 0 : INPUT_BYTES);
        rd('h28,INPUT_FORMAT);
        if ($test$plusargs("cold_link")) begin
            rd('h0c,1);
            $display("QUEUED_CDC_COLD_LINK_PASS signature after user reset, delayed link and full vendor XPM startup");
            $finish;
        end
        do cq('h08,0,0,boot_status); while (!boot_status[0]);
        start(0);
        if ($test$plusargs("abort_pending_result")) begin
            wait (dut.tx_pending);
            @(negedge clk);
            check(!dut.tx_active && host_fences == 0, "result started before descriptor cancellation");
            recovery_request = 1;
            @(posedge clk);
            @(negedge clk);
            check(!dut.tx_active && !dut.tx_pending, "pending result survived force-stop");
            for (int clocks=0; clocks<10000 && !recovery_ack; clocks++)
                @(negedge clk);
            check(recovery_ack && host_fences == 0 && published_count == 0,
                  "reset failed or published a cancelled result");
            recovery_request = 0;
            repeat (100) @(negedge clk);
            rd(0,'h53435003);
            $display("SCU200_EGRESS_PENDING_CANCEL_PASS fences=%0d published=%0d",
                     host_fences, published_count);
            $finish;
        end
        if (HOST_QUEUE_DEPTH == 2) start(1);
        for (int i=0; i<FRAME_COUNT; i++) begin
            int offset;
            offset=i[0] ? 'h140 : 'h100;
            wait_count(i+1);
            rd(offset,i); rd(offset+4,0); rd(offset+8,tag(i));
            rd(offset+12,fixture_key[i]); rd(offset+16,fixture_out[i]); rd(offset+20,0);
            rd(offset+24,tag(i)*111); rd(offset+28,'hcafef00d); rd(offset+40,fixture_out[i]);
            for (int b=0; b<fixture_out[i]; b++)
                $fwrite(output_file,"%c",host_memory[result_dma(i)+b]);
            for (int b=fixture_out[i]; b<((fixture_out[i]+31)/32)*32; b++)
                check(host_memory[result_dma(i)+b]==0,"result tail padding");
            check(host_memory[result_dma(i)+((fixture_out[i]+31)/32)*32]==8'h71,"DMA guard changed");
            wr('h18,i+1);
            if (i+HOST_QUEUE_DEPTH < FRAME_COUNT) start(i+HOST_QUEUE_DEPTH);
            check(fence_at[i] < published_at[i], "completion preceded its requester fence");
            if (i != 0) begin
                if (i == 1 && HOST_QUEUE_DEPTH == 2 && !AV1_REPLAY && !QUALITY_DIAG && !FIXED_AV1)
                    check(inputs_at[i]<fence_at[i-1],"second ProRes picture did not overlap its predecessor");
                if (published_at[i]-published_at[i-1] > max_interval)
                    max_interval=published_at[i]-published_at[i-1];
            end
            $display("QUEUED_CDC_FRAME index=%0d input_pcie_cycle=%0d fence_cycle=%0d publish_cycle=%0d bytes=%0d",
                     i,inputs_at[i],fence_at[i],published_at[i],fixture_out[i]);
            $display("QUEUED_CDC_SERVICE frame=%0d submit_cycle=%0d completion_cycles=%0d",i,
                     submitted_at[i],published_at[i]-submitted_at[i]);
        end
        $fclose(output_file);
        check(hevc_packets==FRAME_COUNT && total_hevc_bytes==input_total && host_fences==FRAME_COUNT &&
              published_count==FRAME_COUNT && packet_read_beats>0 && packet_write_beats>0 &&
              ((FIXED_AV1 || AVC_FULL) ? (frame_read_beats>0 && frame_write_beats>0) :
                           (frame_read_beats==0 && frame_write_beats==0)),
              "incomplete codec workload or shared memory stress");
        if (AVC_FULL) check(avc_commits==FRAME_COUNT, "AVC memory fence return count differed from the capture");
        if (READ_WINDOW > 1) begin
            check(!pending_read && queued_tags == 0 && peak_queued_tags == READ_WINDOW,
                  "tagged reads failed to fill or drain their window");
            $display("PRORES_PCIE_READ_WINDOW credits=%0d peak_queued=%0d",READ_WINDOW,peak_queued_tags);
        end
        if (STRIPE_PAIRS)
            $display("PRORES_STRIPE_FIFO depth=%0d blocked_cycles=%0d other_ready_cycles=%0d",
                     STRIPE_FIFO_DEPTH,stripe_blocked_cycles,stripe_peer_ready_cycles);
        for (int i=0; i<FRAME_COUNT; i++) begin
            int expected_rtt, expected_requests, expected_fragments;
            expected_rtt = host_rc_extra_cycles == 0 ? 2 : host_rc_extra_cycles+1;
            expected_requests = (fixture_in[i]+MAX_RX_REQUEST-1)/MAX_RX_REQUEST;
            expected_fragments = MAX_RX_REQUEST < COMPLETION_BYTES ? expected_requests :
                                 (fixture_in[i] + COMPLETION_BYTES - 1) / COMPLETION_BYTES;
            check(request_count[i] == expected_requests && response_count[i] == expected_requests &&
                  terminal_count[i] == expected_requests && fragment_count[i] == expected_fragments &&
                  padded_read_bytes[i] == ((fixture_in[i]+31)/32)*32, "incorrect read geometry or ownership");
            if (READ_WINDOW == 1)
                check(first_rc_min[i] == expected_rtt && first_rc_max[i] == expected_rtt &&
                      first_rc_sum[i] == longint'(expected_requests)*expected_rtt, "incorrect modeled response latency");
            else
                check(first_rc_min[i] >= expected_rtt, "tagged completion bypassed the modeled host latency");
            check(dma_end_tick[i] > first_rq_tick[i] && dma_end_tick[i] <= inputs_at[i],
                  "codec input did not follow the final DMA response");
            $display("PRORES_PCIE_RX_INPUT frame=%0d input_bytes=%0d bus_bytes=%0d requests=%0d fragments=%0d terminal=%0d first_rq=%0d dma_end=%0d rtt_min=%0d rtt_max=%0d",
                     i,fixture_in[i],padded_read_bytes[i],request_count[i],fragment_count[i],terminal_count[i],
                     first_rq_tick[i],dma_end_tick[i],first_rc_min[i],first_rc_max[i]);
        end
        $display("QUEUED_CDC_DDR packet_reads=%0d packet_writes=%0d frame_reads=%0d frame_writes=%0d reserved=%0d contested=%0d both_clients=%0d",
                 packet_read_beats,packet_write_beats,frame_read_beats,frame_write_beats,
                 reserved_slots,contested_slots,mixed_client_slots);
        $display("QUEUED_CDC_PASS frames=%0d bytes=%0d max_pcie_interval=%0d model_fps=%f pcie_fences=%0d",
                 FRAME_COUNT,output_total,max_interval,250000000.0/real'(max_interval),host_fences);
        report_packet_writes();
        report_packet_reads();
        read_packet_telemetry();
        $finish;
    end
    initial if ($test$plusargs("cold_link")) begin
        recovery_request=1;
        requester_link_reset=1;
        #800 requester_link_reset=0;
        #200 recovery_request=0;
        #29000 $fatal(1,"cold link did not expose BAR recovery_ack=%b codec_link_ready=%b force_latched=%b queue_quiesce=%b",
                       recovery_ack,codec_link_ready,dut.force_latched,dut.quiesce);
    end
    int input_aw[FRAME_COUNT], input_w[FRAME_COUNT], input_b[FRAME_COUNT];
    int input_last_b[FRAME_COUNT];
    int output_aw, output_w, output_b;
    bit packet_write_active, packet_write_is_input;
    int active_write_slot, active_write_remaining;
    int write_frame[2] = '{-2,-1};

    // Independent physical AXI observations, ahead of the memory-model
    // arbiter. Nothing in this observer drives readiness or timing.
    always @(posedge clk) begin : packet_write_scoreboard
        int slot, byte_index, bytes_left, expected_beats, keep_bytes;
        logic [31:0] keep;
        if (reset) begin
            packet_write_active = 0;
            packet_write_is_input = 0;
            active_write_slot = 0;
            active_write_remaining = 0;
            output_aw = 0;
            output_w = 0;
            output_b = 0;
            for (int i=0; i<FRAME_COUNT; i++) begin
                input_aw[i] = 0;
                input_w[i] = 0;
                input_b[i] = 0;
                input_last_b[i] = 0;
            end
        end else begin
        if (bvalid && bready) begin
            if (!packet_write_active || active_write_remaining != 0)
                $fatal(1,"packet B without accepted AW and full W burst");
            if (packet_write_is_input) begin
                input_b[active_write_slot]++;
                input_last_b[active_write_slot] = cycles;
            end else output_b++;
            packet_write_active = 0;
        end
        if (awvalid && awready) begin
            if (packet_write_active || awsize != 3'd5 || awburst != 2'b01 ||
                int'(awaddr[11:0]) + 32*(int'(awlen)+1) > 4096)
                $fatal(1,"bad packet AW: addr=%h len=%0d", awaddr, awlen);
            packet_write_active = 1;
            active_write_remaining = int'(awlen)+1;
            packet_write_is_input = awaddr < BASE+2*INPUT_BYTES;
            if (packet_write_is_input) begin
                slot = awaddr >= BASE+INPUT_BYTES ? 1 : 0;
                if (awaddr == BASE+64'(slot)*INPUT_BYTES) write_frame[slot] += 2;
                slot = write_frame[slot];
                active_write_slot = slot;
                bytes_left = fixture_in[slot]-32*input_w[slot];
                expected_beats = (bytes_left+31)/32;
                if (expected_beats > INPUT_WRITE_BURST_BEATS)
                    expected_beats = INPUT_WRITE_BURST_BEATS;
                if (expected_beats < 1 || active_write_remaining != expected_beats ||
                    awaddr != BASE+64'(slot%2)*INPUT_BYTES+64'(input_w[slot])*32)
                    $fatal(1,"wrong input AW geometry for slot %0d: addr=%h len=%0d",slot,awaddr,awlen);
                input_aw[slot]++;
            end else begin
                if (awlen != 0) $fatal(1,"result store must remain scalar");
                output_aw++;
            end
        end
        if (wvalid && wready) begin
            if (!packet_write_active || active_write_remaining < 1 ||
                wlast !== (active_write_remaining == 1))
                $fatal(1,"bad WLAST or write without AW");
            if (packet_write_is_input) begin
                slot = active_write_slot;
                bytes_left = fixture_in[slot] - input_w[slot]*32;
                keep_bytes = bytes_left < 32 ? bytes_left : 32;
                if (keep_bytes <= 0) $fatal(1,"write beyond input slot picture");
                keep = keep_bytes == 32 ? '1 : (32'h1 << keep_bytes)-1;
                if (wstrb !== keep) $fatal(1,"invalid input WSTRB on slot %0d word %0d",slot,input_w[slot]);
                for (int lane=0; lane<keep_bytes; lane++) begin
                    byte_index = source_dma(slot) + input_w[slot]*32+lane;
                    if (wdata[8*lane+:8] !== host_memory[byte_index])
                        $fatal(1,"incorrect input byte at modeled address %h",byte_index);
                end
                input_w[slot]++;
            end else output_w++;
            active_write_remaining--;
        end
        end
    end

    task automatic report_packet_writes;
        int expected_w, expected_aw, expected_output;
        expected_output = 0;
        for (int slot=0; slot<FRAME_COUNT; slot++) begin
            expected_w = (fixture_in[slot]+31)/32;
            expected_aw = (expected_w+INPUT_WRITE_BURST_BEATS-1)/INPUT_WRITE_BURST_BEATS;
            check(input_aw[slot]==expected_aw && input_b[slot]==expected_aw && input_w[slot]==expected_w &&
                  input_last_b[slot]>0 && input_last_b[slot]<=inputs_at[slot],
                  $sformatf("input DDR counts or final B timing for slot %0d failed",slot));
            expected_output += (fixture_out[slot]+31)/32;
            $display("PACKET_STORE_AXI slot=%0d write_burst_beats=%0d aw=%0d w=%0d b=%0d final_b_tick=%0d",
                     slot,INPUT_WRITE_BURST_BEATS,input_aw[slot],input_w[slot],input_b[slot],input_last_b[slot]);
        end
        check(!packet_write_active && output_w==expected_output && output_aw==expected_output &&
              output_b==expected_output,"scalar result writes or final drain mismatch");
        $display("PACKET_STORE_OUTPUT_AXI aw=%0d w=%0d b=%0d",output_aw,output_w,output_b);
    endtask

    task automatic read_packet_telemetry;
        int word_value;
        rd('h200,'h54505131);
        rd('h204,1);
        rd('h208,FRAME_COUNT);
        rd('h20c,0);
        rd('h210,250000000);
        rd('h214,INPUT_WRITE_BURST_BEATS);
        rd('h218,2);
        rd('h21c,128);
        for(int slot=0; slot<2; slot++) begin
            for(int word=0; word<32; word++) begin
                cq('h240+slot*128+word*4,0,0,word_value);
                $display("PACKET_STORE_TELEMETRY slot=%0d word=%0d value=%08x",slot,word,word_value);
            end
        end
    endtask

    initial #(FULL_PICTURE ? 900000000 : 400000000) $fatal(1,"queued codec pin sim watchdog");
    int input_read_transactions[FRAME_COUNT];
    int input_read_words[FRAME_COUNT];
    int input_read_response_words[FRAME_COUNT];
    int result_read_transactions = 0;
    int result_read_words = 0;
    int packet_ar_left = 0;
    int packet_ar_slot = -1;
    int read_frame[2] = '{-2,-1};
    int packet_reread_width;
    bit reread_cold;
    initial reread_cold = $test$plusargs("cold_link");
    initial if (!$value$plusargs("packet_reread_width=%d", packet_reread_width))
        packet_reread_width = 4;

    always @(posedge clk) begin : observe_packet_reads
        int slot, words_left, expected;
        if (!reset && !reread_cold) begin
            if (arvalid && arready) begin
                if (packet_ar_left != 0) $fatal(1,"Packet reader issued overlapping bursts");
                packet_ar_left = int'(arlen)+1;
                packet_ar_slot = -1;
                if (araddr >= BASE && araddr < BASE+2*INPUT_BYTES) begin
                    slot = araddr >= BASE+INPUT_BYTES ? 1 : 0;
                    if (araddr == BASE+64'(slot)*INPUT_BYTES) read_frame[slot] += 2;
                    slot = read_frame[slot];
                    packet_ar_slot = slot;
                    words_left = (fixture_in[slot]+31)/32 - input_read_words[slot];
                    expected = words_left < packet_reread_width ? words_left : packet_reread_width;
                    if (expected < 1 || packet_ar_left != expected ||
                        araddr != BASE+64'(slot%2)*INPUT_BYTES+64'(input_read_words[slot])*32)
                        $fatal(1,"Incorrect compressed packet AR geometry");
                    input_read_transactions[slot]++;
                    input_read_words[slot] += packet_ar_left;
                end else begin
                    if (packet_ar_left > RESULT_READ_BURST_BEATS ||
                        int'(araddr[11:0])+32*packet_ar_left > 4096)
                        $fatal(1,"Invalid result-store AXI read burst");
                    result_read_transactions++;
                    result_read_words += packet_ar_left;
                end
            end
            if (rvalid && rready) begin
                if (packet_ar_left < 1 || rlast !== (packet_ar_left == 1))
                    $fatal(1,"Incorrect packet RLAST or ownership");
                if (packet_ar_slot >= 0) input_read_response_words[packet_ar_slot]++;
                packet_ar_left--;
            end
        end
    end

    task automatic report_packet_reads;
        int expected_result_reads = 0;
        if (packet_ar_left != 0) $fatal(1,"Packet reread remains in flight");
        for (int slot=0; slot<FRAME_COUNT; slot++) begin
            expected_result_reads += ((fixture_out[slot]+31)/32+RESULT_READ_BURST_BEATS-1)/RESULT_READ_BURST_BEATS;
            if (input_read_words[slot] != (fixture_in[slot]+31)/32 ||
                input_read_words[slot] != input_read_response_words[slot])
                $fatal(1,"Compressed packet reread dropped words");
            $display("PRORES_PACKET_REREAD slot=%0d width=%0d ar=%0d r=%0d", slot,
                     packet_reread_width, input_read_transactions[slot], input_read_response_words[slot]);
        end
        if (result_read_words != output_w || result_read_transactions != expected_result_reads)
            $fatal(1,"Result readback words or burst count did not match");
        $display("PACKET_STORE_RESULT_READ ar=%0d r=%0d",result_read_transactions,result_read_words);
    endtask

endmodule
