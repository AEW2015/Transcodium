// Same-clock NV12-to-AV1 packet using alternating resident source stripes.
module av1_camera_stripe_packet (
    input logic clk, rst,
    input logic frame_start_valid,
    output logic frame_start_ready,
    input logic surface_slot,
    input logic [31:0] surface_lease,
    input logic [32:0] surface_y, surface_uv,
    input logic [6:0] order_hint,
    input logic disable_frame_end_update_cdf,
    input logic context_update_tile_id,
    input logic [2:0] loop_filter_sharpness,
    input logic loop_filter_delta_enabled,

    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [6:0] rid,
    input logic [1:0] rresp,
    input logic rlast,

    output logic out_valid,
    input logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input logic frame_done_ready,
    output logic frame_done_slot,
    output logic [31:0] frame_done_lease,
    output logic frame_error
);
    localparam logic [21:0] UV_OFFSET = 22'd2073600;
    localparam logic [21:0] END_OFFSET = 22'd3110400;
    typedef enum logic [2:0] {IDLE, WAIT_STRIPE, SERVE, RETIRE_STRIPE, DONE} state_t;
    state_t state;
    logic start, packet_start_ready, packet_done, packet_retire, packet_error, source_fault;
    logic fill_valid, fill_ready, fill_done_valid;
    logic [1:0] fill_done_status;
    logic serve_start_ready, serve_finish_valid, serve_finish_ready;
    logic retired_valid, retire_stripe, retired_slot, retired_bank;
    logic [31:0] retired_lease;
    logic [4:0] retired_stripe, stripe, next_fill;
    logic [32:0] saved_y, saved_uv;
    logic [1:0] tile_req_valid, tile_req_ready, tile_rsp_valid, tile_rsp_ready, tile_rsp_error;
    logic [1:0] resident_req_valid, resident_req_ready, last_word_request, source_uv;
    logic [21:0] tile_req_offset[2], y_current, y_next, uv_current, uv_next;
    logic [63:0] tile_rsp_data[2];
    logic [5:0] source_row[2];
    logic [4:0] source_column[2];
    logic [1:0] source_word[2];

    assign frame_error = source_fault || packet_error || (|(tile_rsp_valid & tile_rsp_error));
    assign frame_start_ready = !rst && state == IDLE && packet_start_ready;
    assign start = frame_start_valid && frame_start_ready;
    assign frame_done_valid = !rst && state == DONE;
    assign fill_valid = !rst && state != IDLE && state != DONE && next_fill <= 16 && !frame_error;
    assign y_current = 22'(stripe) * 22'd122880;
    assign uv_current = UV_OFFSET + 22'(stripe) * 22'd61440;
    assign y_next = stripe == 16 ? UV_OFFSET : y_current + 22'd122880;
    assign uv_next = stripe == 16 ? END_OFFSET : uv_current + 22'd61440;
    assign serve_finish_valid = state == SERVE && (stripe == 16 ? packet_done : (&last_word_request));
    assign retire_stripe = state == RETIRE_STRIPE && retired_valid;
    assign packet_retire = retire_stripe && stripe == 16;

    for (genvar t = 0; t < 2; ++t) begin : coordinates
        logic [21:0] first_offset, end_offset;
        logic [11:0] line_index;
        logic [5:0] column;
        logic current_request;
        assign source_uv[t] = tile_req_offset[t] >= UV_OFFSET;
        assign first_offset = source_uv[t] ? uv_current : y_current;
        assign end_offset = source_uv[t] ? uv_next : y_next;
        assign line_index = 12'(tile_req_offset[t][21:5] - first_offset[21:5]);
        assign source_row[t] = 6'(line_index / 12'd60);
        assign column = 6'(line_index % 12'd60);
        assign source_column[t] = 5'(t == 0 ? column : column - 6'd30);
        assign source_word[t] = tile_req_offset[t][4:3];
        assign current_request = tile_req_offset[t] >= first_offset && tile_req_offset[t] < end_offset;
        // A tile holds the first request for its next superblock row until
        // the other tile has finished using the current resident stripe.
        assign last_word_request[t] = tile_req_valid[t] && !current_request &&
                                      tile_req_offset[t] >= end_offset &&
                                      tile_req_offset[t] < end_offset + (source_uv[t] ? 22'd61440 : 22'd122880);
        assign resident_req_valid[t] = state == SERVE && tile_req_valid[t] && current_request;
        assign tile_req_ready[t] = state == SERVE && resident_req_ready[t] && current_request;
    end

    av1_camera_buffered_packet packet (
        .clk, .rst, .frame_start_valid(start), .frame_start_ready(packet_start_ready),
        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_sharpness, .loop_filter_delta_enabled,
        .mem_req_valid(tile_req_valid), .mem_req_ready(tile_req_ready), .mem_req_address(tile_req_offset),
        .mem_rsp_valid(tile_rsp_valid), .mem_rsp_ready(tile_rsp_ready), .mem_rsp_data(tile_rsp_data),
        .out_valid, .out_ready, .out_byte, .out_last, .frame_done_valid(packet_done),
        .frame_done_ready(packet_retire), .frame_error(packet_error)
    );

    av1_camera_stripe_buffer buffer (
        .clk, .rst, .fill_valid, .fill_ready, .fill_slot(frame_done_slot), .fill_bank(next_fill[0]),
        .fill_lease(frame_done_lease), .fill_stripe(next_fill), .fill_y(saved_y), .fill_uv(saved_uv),
        .fill_done_valid, .fill_done_ready(1'b1), .fill_done_slot(), .fill_done_bank(), .fill_done_lease(),
        .fill_done_stripe(), .fill_done_status,
        .serve_start_valid(state == WAIT_STRIPE), .serve_start_ready, .serve_start_slot(frame_done_slot),
        .serve_start_bank(stripe[0]), .serve_start_lease(frame_done_lease), .serve_start_stripe(stripe),
        .serve_finish_valid, .serve_finish_ready, .retired_valid, .retired_ready(state == RETIRE_STRIPE),
        .retired_slot, .retired_bank, .retired_lease, .retired_stripe,
        .req_valid(resident_req_valid), .req_ready(resident_req_ready), .req_uv(source_uv),
        .req_row(source_row), .req_column(source_column), .req_word(source_word),
        .rsp_valid(tile_rsp_valid), .rsp_ready(tile_rsp_ready), .rsp_data(tile_rsp_data), .rsp_error(tile_rsp_error),
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rdata, .rid, .rresp, .rlast
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            source_fault <= 1'b0;
            stripe <= '0;
            next_fill <= '0;
        end else begin
            if (fill_valid && fill_ready) next_fill <= next_fill + 1'b1;
            if (fill_done_valid && fill_done_status != 0) source_fault <= 1'b1;
            case (state)
                IDLE: if (start) begin
                    state <= WAIT_STRIPE;
                    frame_done_slot <= surface_slot;
                    frame_done_lease <= surface_lease;
                    saved_y <= surface_y;
                    saved_uv <= surface_uv;
                    stripe <= '0;
                    next_fill <= '0;
                    source_fault <= 1'b0;
                end
                WAIT_STRIPE: if (serve_start_ready) state <= SERVE;
                SERVE: if (serve_finish_valid && serve_finish_ready) state <= RETIRE_STRIPE;
                RETIRE_STRIPE: if (retire_stripe) begin
                    if (retired_slot != frame_done_slot || retired_bank != stripe[0] ||
                        retired_lease != frame_done_lease || retired_stripe != stripe)
                        source_fault <= 1'b1;
                    if (stripe == 16) begin
                        state <= DONE;
                    end else begin
                        stripe <= stripe + 1'b1;
                        state <= WAIT_STRIPE;
                    end
                end
                DONE: if (frame_done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
