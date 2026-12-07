`timescale 1ns/1ps

// Isolated skip-only HEVC between compressed access units and the pitched
// NV12 reader. Both decoded IDRs and validated aliases use the surface FIFO.
module hevc_ip_surface_axi #(
    parameter int WIDTH = 128,
    parameter int HEIGHT = 112,
    parameter int Y_PITCH = 160,
    parameter int C_PITCH = 96,
    parameter int SLOT_STRIDE = 32768,
    parameter int PACKET_CAPACITY = 512,
    parameter int READ_BURST_BEATS = 4,
    parameter int QUEUE_DEPTH = 128,
    parameter logic [63:0] FRAME_BASE = 0,
    parameter bit PROFILE = 0, PRELOAD_CONTEXTS = 1
) (
    input logic clk, reset, soft_reset,
    output logic soft_reset_done,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    output logic info_valid, info_supported,
    input logic info_ready,
    output logic pixel_valid, pixel_uv, pixel_last,
    input logic pixel_ready,
    output logic [31:0] pixel_data,

    output logic packet_done, packet_supported, packet_malformed, packet_idr,
    output logic picture_reserve, picture_write, accepted_alias,
    output logic reference_valid, reference_bank, bus_error,
    output wire [73:0] perf,

    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [1:0] rresp,
    input logic rlast,
    output logic awvalid,
    input logic awready,
    output logic [63:0] awaddr,
    output logic [7:0] awlen,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp
);
    localparam int CTU_COLUMNS = WIDTH/32;
    localparam int ROOTS = CTU_COLUMNS*((HEIGHT+31)/32);
    localparam int HALF_ROW_COLUMNS = HEIGHT%32 == 16 ? CTU_COLUMNS : 0;
    localparam int PACKET_ADDR_BITS = $clog2(PACKET_CAPACITY);
    localparam int PACKET_COUNT_BITS = $clog2(PACKET_CAPACITY+1);
    typedef enum logic [2:0] {
        CAPTURE, CLASSIFY, RESERVE_IDR, REPLAY_IDR, DRAIN_IDR, ENQUEUE_ALIAS, REARM
    } phase_t;
    phase_t phase;

    logic [PACKET_COUNT_BITS-1:0] received;
    logic replay_valid, replay_last;
    logic [7:0] replay_data;
    logic capture_closed, overflow, saw_vcl, extra_vcl, saw_parameter;
    logic [5:0] vcl_type;
    logic annex_ready, rbsp_valid, rbsp_ready, rbsp_first, rbsp_last, rbsp_au_last, frame_error;
    logic [7:0] rbsp_data;
    logic [5:0] nal_type;
    logic p_ready, p_result, p_skip, p_malformed, p_seen, p_qualified;
    logic [7:0] p_poc, candidate_poc, reference_poc;
    logic [10:0] p_distance, p_last_used_distance, reference_depth;
    logic [15:0] reference_epoch, candidate_epoch;
    logic candidate_alias, candidate_malformed;

    logic picture_ready, alias_ready, result_ready, result_qualified;
    logic idr_ready, idr_status_valid, idr_supported, idr_malformed;
    logic [2:0] plane_valid, plane_ready;
    logic [2:0][12:0] plane_x, plane_y;
    logic [2:0][31:0] plane_data;
    logic write_valid, write_flush, write_ready, write_idle, write_error;
    logic [31:0] write_addr, write_data;
    logic read_valid, read_invalidate, read_ready, read_rsp_valid, read_rsp_ready, read_error;
    logic [31:0] read_addr, read_rsp_data;

    wire pipeline_reset = reset || soft_reset;

    wire frontend_active = phase == CAPTURE || phase == CLASSIFY;
    wire idr_active = phase == REPLAY_IDR || phase == DRAIN_IDR;
    wire take_byte = in_valid && in_ready;
    wire take_rbsp = rbsp_valid && rbsp_ready;
    wire frontend_done = (take_rbsp && rbsp_au_last) || (capture_closed && frame_error && annex_ready);
    wire is_idr = vcl_type == 19 || vcl_type == 20;
    wire alias_qualified = candidate_alias && reference_valid && candidate_epoch == reference_epoch;
    wire idr_commit = phase == DRAIN_IDR && idr_status_valid && result_ready;
    wire alias_commit = phase == ENQUEUE_ALIAS && alias_ready;

    assign in_ready = !pipeline_reset && phase == CAPTURE && !capture_closed && annex_ready;
    assign rbsp_ready = nal_type == 1 ? p_ready : 1'b1;
    assign packet_done = idr_commit || alias_commit;
    assign packet_idr = phase == DRAIN_IDR;
    assign packet_supported = packet_idr ? result_qualified : alias_qualified;
    assign packet_malformed = packet_idr ? idr_malformed : candidate_malformed;
    assign picture_reserve = phase == RESERVE_IDR && picture_ready;
    assign picture_write = write_valid && write_ready;
    assign accepted_alias = alias_commit && alias_qualified;
    assign bus_error = write_error || (read_rsp_valid && read_error);

    if (PROFILE) begin : profile
        logic [PACKET_COUNT_BITS-1:0] replayed;
        logic [21:0] writes;
        logic [9:0] capture_crc, replay_crc;
        function automatic logic [9:0] crc_byte(input logic [9:0] previous, input logic [7:0] data);
            logic [9:0] crc;
            crc = previous ^ {data, 2'b0};
            for (int bit_index = 0; bit_index < 8; bit_index++)
                crc = {crc[8:0], 1'b0} ^ (crc[9] ? 10'h233 : 10'd0);
            return crc;
        endfunction
        assign perf = {capture_crc, replay_crc, writes, 6'b0, idr_malformed, idr_supported,
                       idr_status_valid, idr_ready, replay_valid, phase, 18'(replayed)};
        always_ff @(posedge clk) begin
            if (reset || (take_byte && received == 0)) begin
                replayed <= 0;
                writes <= 0;
                capture_crc <= reset ? 0 : crc_byte(0, in_data);
                replay_crc <= 0;
            end else begin
                if (take_byte) capture_crc <= crc_byte(capture_crc, in_data);
                if (replay_valid && idr_ready) begin
                    replayed <= replayed + 1'b1;
                    replay_crc <= crc_byte(replay_crc, replay_data);
                end
                if (picture_write) writes <= writes + 1'b1;
            end
        end
    end else begin : no_profile
        assign perf = 0;
    end

    hevc_annex_b framing (
        .clk, .reset(pipeline_reset || !frontend_active),
        .in_valid(in_valid && phase == CAPTURE && !capture_closed), .in_ready(annex_ready), .in_data, .in_last,
        .out_valid(rbsp_valid), .out_ready(rbsp_ready), .out_data(rbsp_data),
        .out_nal_type(nal_type), .out_first(rbsp_first), .out_last(rbsp_last),
        .out_au_last(rbsp_au_last), .malformed(frame_error)
    );

    hevc_first_ctu #(
        .ZERO_INTRA_CTUS(ROOTS), .SKIP_P_COLUMNS(CTU_COLUMNS), .HALF_ROW_COLUMNS(HALF_ROW_COLUMNS)
    ) skip_syntax (
        .clk, .reset(pipeline_reset || !frontend_active),
        .in_valid(rbsp_valid && nal_type == 1), .in_ready(p_ready), .in_data(rbsp_data),
        .in_nal_type(nal_type), .in_first(rbsp_first), .in_last(rbsp_last),
        .result_valid(p_result), .result_ready(1'b1), .slice_qp(), .split_cu_flag(),
        .first_cu_skip(), .first_cu_intra(), .first_ref_distance(p_distance),
        .last_used_ref_distance(p_last_used_distance), .merge_index(), .zero_mv_candidate(),
        .zero_intra_ctu(), .skip_picture(p_skip), .picture_poc(p_poc),
        .intra_dc_level(), .intra_leaf_valid(), .intra_leaf_ready(1'b1),
        .intra_leaf_index(), .intra_leaf_ctu(), .intra_leaf_ctu_x(), .intra_leaf_ctu_y(),
        .intra_leaf_dc_mode(), .split_intra_picture(), .malformed(p_malformed)
    );

    hevc_natural_decoder #(
        .ROOTS(ROOTS), .QUEUE_DEPTH(QUEUE_DEPTH), .PRELOAD_RESIDUAL_CONTEXTS(PRELOAD_CONTEXTS),
        .PRELOAD_SYNTAX_CONTEXTS(PRELOAD_CONTEXTS), .PREPARE_RESIDUAL_GROUP_CONTEXTS(PRELOAD_CONTEXTS)
    ) intra (
        .clk, .reset(pipeline_reset || !idr_active), .in_valid(replay_valid), .in_ready(idr_ready),
        .in_last(replay_last), .in_data(replay_data),
        .pixel_valid(plane_valid), .pixel_last(), .pixel_ready(plane_ready),
        .pixel_x(plane_x), .pixel_y(plane_y), .pixel(plane_data),
        .result_valid(idr_status_valid), .result_supported(idr_supported), .malformed(idr_malformed),
        .result_ready
    );

    hevc_natural_reference_surface_io #(
        .WIDTH(WIDTH), .HEIGHT(HEIGHT), .Y_PITCH(Y_PITCH), .C_PITCH(C_PITCH), .SLOT_STRIDE(SLOT_STRIDE)
    ) surfaces (
        .clk, .reset(pipeline_reset), .picture_valid(phase == RESERVE_IDR), .picture_ready,
        .result_valid(phase == DRAIN_IDR && idr_status_valid),
        .result_supported(idr_supported && !idr_malformed), .planes_idle(1'b1),
        .result_ready, .result_qualified,
        .alias_valid(phase == ENQUEUE_ALIAS), .alias_supported(candidate_alias),
        .alias_epoch(candidate_epoch), .alias_ready, .reference_valid, .reference_bank, .reference_epoch,
        .plane_valid, .plane_ready, .plane_x, .plane_y, .plane_data,
        .info_valid, .info_supported, .info_ready, .pixel_valid, .pixel_ready, .pixel_data, .pixel_uv, .pixel_last,
        .write_valid, .write_flush, .write_ready, .write_idle, .memory_error(write_error), .write_addr, .write_data,
        .read_valid, .read_invalidate, .read_ready, .read_addr, .read_rsp_valid, .read_rsp_ready, .read_rsp_data
    );

    pitched_word_ddr #(.READ_BURST_BEATS(READ_BURST_BEATS), .WRITE_GATHER_LINES(16)) frame_ddr (
        .clk, .reset, .soft_reset, .soft_reset_done,
        .write_valid, .write_flush, .write_ready, .write_idle, .write_error,
        .write_address(FRAME_BASE + 64'(write_addr)), .write_word(write_data),
        .read_valid, .read_invalidate, .read_ready, .read_address(FRAME_BASE + 64'(read_addr)),
        .response_valid(read_rsp_valid), .response_ready(read_rsp_ready),
        .response_word(read_rsp_data), .response_error(read_error),
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp, .rlast,
        .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp
    );

    hevc_idr_replay #(.CAPACITY(PACKET_CAPACITY)) captured_idr (
        .clk, .reset(pipeline_reset),
        .capture_valid(take_byte && received < PACKET_COUNT_BITS'(PACKET_CAPACITY)),
        .capture_index(received[PACKET_ADDR_BITS-1:0]), .capture_data(in_data),
        .replay_enable(phase == REPLAY_IDR), .packet_bytes(received),
        .replay_valid, .replay_ready(idr_ready), .replay_data, .replay_last
    );

    always_ff @(posedge clk) begin
        if (pipeline_reset || phase == REARM) begin
            phase <= CAPTURE;
            received <= 0;
            capture_closed <= 0;
            overflow <= 0;
            saw_vcl <= 0;
            extra_vcl <= 0;
            saw_parameter <= 0;
            vcl_type <= 0;
            p_seen <= 0;
            p_qualified <= 0;
            candidate_poc <= 0;
            candidate_epoch <= 0;
            candidate_alias <= 0;
            candidate_malformed <= 0;
            if (pipeline_reset) begin
                reference_poc <= 0;
                reference_depth <= 0;
            end
        end else begin
            if (take_byte) begin
                if (received < PACKET_COUNT_BITS'(PACKET_CAPACITY))
                    received <= received + 1'b1;
                else
                    overflow <= 1;
                capture_closed <= in_last;
            end
            if (take_rbsp && rbsp_first) begin
                if (nal_type < 32) begin
                    if (saw_vcl)
                        extra_vcl <= 1;
                    else
                        vcl_type <= nal_type;
                    saw_vcl <= 1;
                end
                if (nal_type >= 32 && nal_type <= 34)
                    saw_parameter <= 1;
            end
            if (p_result) begin
                p_seen <= 1;
                p_qualified <= p_skip && p_distance == 1 && p_last_used_distance <= reference_depth;
                candidate_poc <= p_poc;
            end

            case (phase)
                CAPTURE: if (frontend_done) phase <= CLASSIFY;
                CLASSIFY: begin
                    if (frame_error || overflow || !saw_vcl || extra_vcl || p_malformed) begin
                        candidate_malformed <= frame_error || p_malformed;
                        phase <= ENQUEUE_ALIAS;
                    end else if (is_idr) begin
                        phase <= RESERVE_IDR;
                    end else if (vcl_type != 1 || saw_parameter || !reference_valid) begin
                        phase <= ENQUEUE_ALIAS;
                    end else if (p_seen) begin
                        candidate_alias <= p_qualified && candidate_poc == reference_poc + 8'd1;
                        candidate_epoch <= reference_epoch;
                        phase <= ENQUEUE_ALIAS;
                    end
                end
                RESERVE_IDR: if (picture_ready) phase <= REPLAY_IDR;
                REPLAY_IDR: if (replay_valid && idr_ready && replay_last) phase <= DRAIN_IDR;
                DRAIN_IDR: if (idr_commit) begin
                    if (result_qualified) begin
                        reference_poc <= 0;
                        reference_depth <= 1;
                    end
                    phase <= REARM;
                end
                ENQUEUE_ALIAS: if (alias_commit) begin
                    if (alias_qualified) begin
                        reference_poc <= candidate_poc;
                        if (!(&reference_depth))
                            reference_depth <= reference_depth + 1'b1;
                    end
                    phase <= REARM;
                end
                default: phase <= CAPTURE;
            endcase
        end
    end
endmodule
