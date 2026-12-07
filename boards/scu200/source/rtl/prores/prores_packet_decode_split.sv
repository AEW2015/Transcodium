`timescale 1ns/1ps

// Slice-parallel entropy with two coefficient banks per lane. One IDCT
// reconstructs the completed banks in packet order.
module prores_packet_decode_split #(
    parameter int LANES = 2,
    parameter int BUFFER_BYTES = 8192,
    parameter bit INTERLEAVED_IDCT = 0,
    parameter bit READ_CLEAR = 0,
    parameter bit STREAM_CAPTURE = 0,
    parameter bit DIRECT_STREAM = 0,
    parameter bit PARALLEL_PASSES = 0,
    parameter bit BUFFER_PAYLOAD = 0,
    parameter bit TRACE_BLOCK = 0,
    parameter bit TRACE_SLICE = 0,
    parameter bit TRACE_STAGES = 0,
    parameter bit PROFILE_ACTIVITY = 0
) (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    output logic frame_valid,
    input logic frame_ready,
    output logic [15:0] width, height, slice_count,
    output logic [7:0] color_primaries, transfer_characteristics, matrix_coefficients,
    output logic out_valid,
    input logic out_ready,
    output logic [1:0] out_plane,
    output logic [12:0] out_x, out_y,
    output logic [15:0] out_slice,
    output logic [7:0][9:0] out_pixel,
    output logic [7:0] out_keep,
    output logic status_valid,
    input logic status_ready,
    output logic [3:0] status,
    input logic [5:0] trace_index,
    output logic [31:0] trace_word,
    output logic [1:0] trace_seen,
    output wire [4:0] profile_activity,
    output logic [415:0] slice_fault,
    output logic [2:0][31:0] coefficient_trace
);
    localparam int LANE_BITS = LANES > 1 ? $clog2(LANES) : 1;
    localparam int COUNT_BITS = $clog2(2*LANES+1);
    typedef struct packed {
        logic [15:0] slice_index;
        logic [12:0] mb_x, mb_y;
        logic [3:0] mb_width;
        logic [9:0] qscale;
        logic [15:0] y_bytes, cb_bytes, cr_bytes;
    } slice_t;
    localparam int DESC_BITS = $bits(slice_t);
    typedef enum logic [1:0] {IDLE, SCALE, START, RECONSTRUCT} transform_state_t;
    transform_state_t transform_state;
    slice_t parsed_slice, scheduled_slice, active_slice;

    logic parser_in_ready, parser_frame_valid, parser_status_valid, parser_status_ready;
    logic [2:0] parser_status;
    logic slice_valid, slice_ready;
    logic payload_valid, payload_ready, payload_last;
    logic [1:0] payload_plane;
    logic [7:0] payload_data;
    logic [6:0] matrix_read;
    logic [63:0][7:0] raw_y, raw_uv;
    logic [7:0] y_weight, uv_weight;
    logic [5:0] scale_index;
    logic [7:0][7:0][15:0] scaled_y, scaled_uv;

    logic dispatch_pending, filling, packet_closed, aborting;
    logic [COUNT_BITS-1:0] in_flight;
    logic [LANE_BITS-1:0] fill_lane, scheduled_lane, active_lane;
    logic scheduled_bank, active_bank;
    logic schedule_ready, transform_valid, release_ready, release_valid;
    logic [1:0] transform_status;
    logic [LANES-1:0] lane_start_valid, lane_start_ready, lane_in_ready;
    logic [LANES-1:0] lane_done_valid, lane_done_ready, lane_bank;
    logic [LANES-1:0][1:0] lane_status;
    logic [LANES-1:0][DESC_BITS-1:0] lane_desc;
    logic [LANES-1:0][7:0][15:0] lane_levels;

    logic transform_read, transform_read_bank, transform_ready, transform_done, pixels_valid;
    logic [8:0] transform_row;
    logic [4:0] block_index;
    logic [2:0] pixel_row;

    wire sub_reset = reset || aborting;
    wire parser_failed = parser_status_valid && parser_status != 0;
    wire buffer_overflow = 18'(parsed_slice.y_bytes) + 18'(parsed_slice.cb_bytes) +
                           18'(parsed_slice.cr_bytes) > 18'(BUFFER_BYTES);
    wire report_input_open = !packet_closed && !status_valid;
    wire output_can_abort = !out_valid || out_ready;
    wire dispatch_valid = slice_valid && !filling && !dispatch_pending && !aborting && !buffer_overflow;
    wire admit = dispatch_valid && schedule_ready;
    wire overflow_rejected = slice_valid && slice_ready && buffer_overflow && !aborting;
    wire worker_valid, worker_end;
    wire [7:0] worker_data;
    wire worker_take = worker_valid && filling && lane_in_ready[fill_lane];
    wire last_slice_byte = worker_take && worker_end;
    wire accept_transform = transform_valid && transform_state == IDLE;
    wire decoder_failed = accept_transform && transform_status != 0;
    wire [5:0] matrix_write = 6'(matrix_read - 1'b1);
    wire matrices_ready = matrix_read == 65;
    wire luma = out_plane == 0;
    wire lower_block = luma ? block_index[1] : block_index[0];
    wire [15:0] component_width = luma ? width : 16'(({1'b0, width} + 17'd1) >> 1);

    assign in_ready = parser_in_ready && report_input_open;
    assign frame_valid = parser_frame_valid && matrices_ready;
    assign slice_ready = aborting || (!filling && !dispatch_pending &&
                         (buffer_overflow ? output_can_abort : schedule_ready));
    if (BUFFER_PAYLOAD) begin : registered_payload
        logic [8:0] queue [2];
        logic [1:0] occupied;
        logic head, tail;
        wire push = !aborting && payload_valid && payload_ready;
        assign payload_ready = aborting || (filling && occupied != 2);
        assign worker_valid = occupied != 0;
        assign {worker_end, worker_data} = queue[head];

        always_ff @(posedge clk) begin
            if (sub_reset) begin
                occupied <= 0;
                head <= 0;
                tail <= 0;
            end else begin
                if (push) begin
                    queue[tail] <= {payload_last && payload_plane == 2, payload_data};
                    tail <= !tail;
                end
                if (worker_take) head <= !head;
                case ({push, worker_take})
                    2'b10: occupied <= occupied + 1'b1;
                    2'b01: occupied <= occupied - 1'b1;
                    default: ;
                endcase
            end
        end
    end else begin : direct_payload
        assign payload_ready = aborting || (filling && lane_in_ready[fill_lane]);
        assign worker_valid = payload_valid;
        assign worker_end = payload_last && payload_plane == 2;
        assign worker_data = payload_data;
    end
    assign parser_status_ready = !parser_failed || output_can_abort;
    assign release_valid = transform_state == RECONSTRUCT && transform_done;
    assign out_valid = !aborting && transform_state == RECONSTRUCT && pixels_valid && |out_keep;
    assign out_slice = active_slice.slice_index;
    assign out_x = luma ?
        (active_slice.mb_x << 4) + (13'(block_index[4:2]) << 4) + (13'(block_index[0]) << 3) :
        (active_slice.mb_x << 3) + (13'(block_index[4:1]) << 3);
    assign out_y = (active_slice.mb_y << 4) + (13'(lower_block) << 3) + 13'(pixel_row);

    if (PROFILE_ACTIVITY) begin : activity
        wire [LANES-1:0] entropy_active = ~lane_start_ready;
        assign profile_activity = {
            transform_state == IDLE && in_flight != 0 && !transform_valid,
            transform_state != IDLE,
            3'(entropy_active)
        };
    end else begin : no_activity
        assign profile_activity = '0;
    end

    for (genvar k = 0; k < 8; k++) begin : visible_pixels
        assign out_keep[k] = 16'(out_y) < height && 16'(out_x) + 16'(k) < component_width;
    end

    prores422_packet_parser framing (
        .clk, .reset, .in_valid(in_valid && report_input_open), .in_last, .in_data,
        .in_ready(parser_in_ready), .frame_valid(parser_frame_valid), .frame_ready(frame_ready && matrices_ready),
        .width, .height, .slice_count, .color_primaries, .transfer_characteristics, .matrix_coefficients,
        .qmat_index(matrix_read[5:0]), .luma_qmat(y_weight), .chroma_qmat(uv_weight),
        .slice_valid, .slice_ready, .slice_index(parsed_slice.slice_index),
        .slice_mb_x(parsed_slice.mb_x), .slice_mb_y(parsed_slice.mb_y), .slice_mb_width(parsed_slice.mb_width),
        .slice_qscale(parsed_slice.qscale), .slice_y_bytes(parsed_slice.y_bytes),
        .slice_u_bytes(parsed_slice.cb_bytes), .slice_v_bytes(parsed_slice.cr_bytes),
        .payload_valid, .payload_last, .payload_ready, .payload_plane, .payload_data,
        .status_valid(parser_status_valid), .status_ready(parser_status_ready), .packet_status(parser_status)
    );

    prores_slice_scheduler #(.LANES(LANES), .BANKS_PER_LANE(2), .DESC_BITS(DESC_BITS)) scheduler (
        .clk, .reset(sub_reset), .slice_valid(dispatch_valid), .slice_desc(parsed_slice),
        .slice_ready(schedule_ready), .decode_start_valid(lane_start_valid),
        .decode_start_ready(lane_start_ready), .decode_desc(lane_desc), .decode_bank(lane_bank),
        .decode_done_valid(lane_done_valid), .decode_status(lane_status), .decode_done_ready(lane_done_ready),
        .transform_start_valid(transform_valid), .transform_start_ready(transform_state == IDLE),
        .transform_desc(scheduled_slice), .transform_lane(scheduled_lane), .transform_bank(scheduled_bank),
        .transform_status, .transform_release_valid(release_valid), .transform_release_ready(release_ready)
    );

    wire [LANES-1:0][287:0] lane_io_trace;
    if (TRACE_SLICE) begin : first_failed_slice
        slice_t descriptor [LANES];
        logic [LANES-1:0] failed;
        for (genvar lane = 0; lane < LANES; lane++) begin : observe_lane
            wire [15:0] written = lane_io_trace[lane][15:0];
            wire [15:0] consumed = lane_io_trace[lane][47:32];
            wire [31:0] write_crc = lane_io_trace[lane][95:64];
            wire [31:0] entropy_crc = lane_io_trace[lane][127:96];
            assign failed[lane] = lane_done_valid[lane] &&
                (lane_status[lane] != 0 || written != consumed || write_crc != entropy_crc);
            always_ff @(posedge clk)
                if (lane_start_valid[lane] && lane_start_ready[lane])
                    descriptor[lane] <= slice_t'(lane_desc[lane]);
        end

        always_ff @(posedge clk) begin
            if (reset || (frame_valid && frame_ready)) begin
                slice_fault <= '0;
            end else if (!slice_fault[31]) begin
                // Higher-priority assignment wins if two workers fail simultaneously.
                for (int lane = LANES - 1; lane >= 0; lane--) begin
                    if (failed[lane]) begin
                        slice_fault[31:0] <= {1'b1, 2'(lane), lane_status[lane], 11'd0,
                                              descriptor[lane].slice_index};
                        slice_fault[63:32] <= {2'd0, descriptor[lane].mb_width,
                                               descriptor[lane].mb_y, descriptor[lane].mb_x};
                        slice_fault[95:64] <= {descriptor[lane].cr_bytes, 6'd0,
                                               descriptor[lane].qscale};
                        slice_fault[127:96] <= {descriptor[lane].cb_bytes, descriptor[lane].y_bytes};
                        slice_fault[415:128] <= lane_io_trace[lane];
                    end
                end
            end
        end
    end else begin : no_failed_slice
        assign slice_fault = '0;
    end

    for (genvar lane = 0; lane < LANES; lane++) begin : worker
        wire slice_t desc = slice_t'(lane_desc[lane]);
        prores_buffered_coeff_slice #(
            .BUFFER_BYTES(BUFFER_BYTES), .READ_CLEAR(READ_CLEAR),
            .STREAM_CAPTURE(STREAM_CAPTURE), .DIRECT_STREAM(DIRECT_STREAM), .TRACE_SLICE(TRACE_SLICE)
        ) entropy (
            .clk, .reset(sub_reset), .start_valid(lane_start_valid[lane]), .start_ready(lane_start_ready[lane]),
            .start_bank(lane_bank[lane]), .mb_width(desc.mb_width),
            .y_bytes(desc.y_bytes), .cb_bytes(desc.cb_bytes), .cr_bytes(desc.cr_bytes),
            .in_valid(worker_valid && filling && fill_lane == LANE_BITS'(lane)),
            .in_last(worker_end), .in_data(worker_data), .in_ready(lane_in_ready[lane]),
            .status_valid(lane_done_valid[lane]), .status_ready(lane_done_ready[lane]), .status(lane_status[lane]),
            .read_enable(transform_read && active_lane == LANE_BITS'(lane)),
            .read_bank(transform_read_bank), .read_row(transform_row), .read_levels(lane_levels[lane]),
            .slice_io_trace(lane_io_trace[lane])
        );
    end

    prores_slice_idct_rows #(.INTERLEAVED(INTERLEAVED_IDCT), .PARALLEL_PASSES(PARALLEL_PASSES)) reconstruct (
        .clk, .reset(sub_reset), .start_valid(transform_state == START), .start_ready(transform_ready),
        .start_bank(active_bank), .mb_width(active_slice.mb_width), .scaled_y, .scaled_uv,
        .read_enable(transform_read), .read_bank(transform_read_bank), .read_row(transform_row),
        .read_levels(lane_levels[active_lane]), .out_valid(pixels_valid),
        .out_ready(out_ready || !(|out_keep)), .out_pixel,
        .out_plane, .out_block(block_index), .out_row(pixel_row),
        .done_valid(transform_done), .done_ready(release_ready)
    );

    always_ff @(posedge clk) begin
        if (sub_reset) begin
            filling <= 0;
            dispatch_pending <= 0;
            transform_state <= IDLE;
            in_flight <= 0;
        end else begin
            if (admit)
                dispatch_pending <= 1;
            for (int lane = 0; lane < LANES; lane++)
                if (lane_start_valid[lane] && lane_start_ready[lane]) begin
                    dispatch_pending <= 0;
                    filling <= 1;
                    fill_lane <= LANE_BITS'(lane);
                end
            if (last_slice_byte)
                filling <= 0;

            case (transform_state)
                IDLE: if (accept_transform && !decoder_failed) begin
                    active_slice <= scheduled_slice;
                    active_lane <= scheduled_lane;
                    active_bank <= scheduled_bank;
                    scale_index <= 0;
                    transform_state <= SCALE;
                end
                SCALE: begin
                    scaled_y[scale_index[5:3]][scale_index[2:0]] <= raw_y[scale_index] * active_slice.qscale;
                    scaled_uv[scale_index[5:3]][scale_index[2:0]] <= raw_uv[scale_index] * active_slice.qscale;
                    scale_index <= scale_index + 1'b1;
                    if (scale_index == 63)
                        transform_state <= START;
                end
                START: if (transform_ready)
                    transform_state <= RECONSTRUCT;
                RECONSTRUCT: if (release_valid && release_ready)
                    transform_state <= IDLE;
                default: transform_state <= IDLE;
            endcase
            case ({admit, (release_valid && release_ready)})
                2'b10: in_flight <= in_flight + 1'b1;
                2'b01: in_flight <= in_flight - 1'b1;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset || (status_valid && status_ready)) begin
            packet_closed <= 0;
            aborting <= 0;
            status_valid <= 0;
            status <= 0;
            matrix_read <= 0;
        end else begin
            if (parser_frame_valid && !matrices_ready) begin
                if (matrix_read != 0) begin
                    raw_y[matrix_write] <= y_weight;
                    raw_uv[matrix_write] <= uv_weight;
                end
                matrix_read <= matrix_read + 1'b1;
            end
            if (parser_status_valid && parser_status_ready) begin
                packet_closed <= 1;
                if (parser_failed) begin
                    aborting <= 1;
                    status <= {1'b0, parser_status};
                end
            end
            if (!(parser_failed && parser_status_ready)) begin
                if (overflow_rejected) begin
                    aborting <= 1;
                    status <= 12;
                end else if (decoder_failed) begin
                    aborting <= 1;
                    status <= {2'b10, transform_status};
                end
            end
            if (packet_closed && in_flight == 0)
                status_valid <= 1;
        end
    end
    if (TRACE_STAGES) begin : coefficient_fingerprints
        logic pending;
        logic [1:0] plane;
        wire [9:0] end_y = 10'(active_slice.mb_width) << 5;
        wire [9:0] end_u = end_y + (10'(active_slice.mb_width) << 4);
        wire [127:0] levels = lane_levels[active_lane];
        wire [31:0] folded = levels[31:0] ^ {levels[62:32], levels[63]} ^
                             {levels[92:64], levels[95:93]} ^
                             {levels[120:96], levels[127:121]};
        wire [31:0] prior = coefficient_trace[plane];
        always_ff @(posedge clk) begin
            if (reset || (frame_valid && frame_ready)) begin
                coefficient_trace <= '0;
                pending <= 0;
            end else begin
                pending <= transform_read;
                if (transform_read)
                    plane <= 10'(transform_row) < end_y ? 0 :
                             10'(transform_row) < end_u ? 1 : 2;
                if (pending)
                    coefficient_trace[plane] <= {prior[26:0], prior[31:27]} + folded;
            end
        end
    end else begin : no_coefficient_fingerprints
        assign coefficient_trace = '0;
    end

    if (TRACE_BLOCK) begin : block_trace
        // First differing luma block in the Boat crop, before downscaling.
        logic [127:0] levels [8], pixels [8];
        logic level_pending;
        logic [2:0] level_row;
        wire target = active_slice.mb_x == 72 && active_slice.mb_y == 40;
        wire level_request = target && transform_read && transform_row[8:3] == 6;
        wire pixel_beat = out_valid && out_ready && out_plane == 0 &&
                          out_x == 1168 && out_y[12:3] == 81;
        wire [127:0] selected = trace_index[5] ? pixels[trace_index[4:2]] : levels[trace_index[4:2]];
        assign trace_word = selected[32*trace_index[1:0]+:32];

        always_ff @(posedge clk) begin
            if (reset || (frame_valid && frame_ready)) begin
                trace_seen <= 0;
                level_pending <= 0;
            end else begin
                level_pending <= level_request;
                if (level_request) level_row <= transform_row[2:0];
                if (level_pending) begin
                    levels[level_row] <= lane_levels[active_lane];
                    if (level_row == 7) trace_seen[0] <= 1;
                end
                if (pixel_beat) begin
                    pixels[out_y[2:0]] <= {48'd0, out_pixel};
                    if (out_y[2:0] == 7) trace_seen[1] <= 1;
                end
            end
        end
    end else begin : no_trace
        assign trace_word = 0;
        assign trace_seen = 0;
    end
endmodule
