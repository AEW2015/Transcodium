// Encode a q120 AV1 camera tile from live predictor borders and source pixels.
module av1_dc_live_camera_tile #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic tile_enable_update,

    output logic [1:0] block_plane,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    input  logic border_valid,
    output logic border_ready,
    input  logic [255:0] top_border, left_border,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] samples,

    output logic recon_valid,
    input  logic recon_ready,
    output logic [4:0] recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic recon_last,
    output logic summary_valid,
    input  logic summary_ready,
    output logic summary_nonzero,
    output logic signed [20:0] summary_dc,

    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [ADDR_BITS:0] tile_length,
    output logic tile_error
);
    typedef enum logic [2:0] {IDLE, REQUEST_CONTEXT, ADMIT_BORDER, ENCODE, END_LEAF, DRAIN} state_t;
    state_t state;
    logic launch, writer_init_ready, writer_active, writer_symbol_ready, writer_leaf_ready, writer_error;
    logic neighbor_init_ready, neighbor_start_ready, neighbor_context_valid;
    logic neighbor_retire_ready, neighbor_complete, neighbor_error;
    logic fault, lane, begin_block, active, summary_fire, recon_fire;
    logic pixels_done, summary_done, leaf_finished;
    logic [3:0] skip_context;
    logic [1:0] sign_context;

    logic [1:0] lane_border_ready, lane_pixel_ready, lane_recon_valid, lane_recon_last;
    logic [1:0] lane_symbol_valid, lane_done_valid, lane_done_error, lane_done_nonzero;
    logic [4:0] lane_recon_x[2], lane_recon_y[2], lane_symbol_context[2];
    logic [31:0] lane_recon_pixels[2];
    logic [2:0] lane_symbol_kind[2];
    logic [3:0] lane_symbol_value[2], lane_symbol_alphabet[2];
    logic signed [20:0] lane_done_dc[2];

    assign tile_error = fault || writer_error || neighbor_error;
    assign tile_init_ready = !rst && state == IDLE && writer_init_ready && neighbor_init_ready && !tile_error;
    assign launch = tile_init_valid && tile_init_ready;
    assign lane = block_plane != 0;
    assign active = state == ENCODE && !tile_error;
    assign border_ready = state == ADMIT_BORDER && neighbor_context_valid && lane_border_ready[lane] && !tile_error;
    assign begin_block = border_valid && border_ready;
    assign pixel_ready = active && lane_pixel_ready[lane];
    assign recon_valid = active && lane_recon_valid[lane];
    assign recon_x = lane_recon_x[lane];
    assign recon_y = lane_recon_y[lane];
    assign recon_pixels = lane_recon_pixels[lane];
    assign recon_last = lane_recon_last[lane];
    assign recon_fire = recon_valid && recon_ready && recon_last;
    assign summary_valid = active && lane_done_valid[lane] && neighbor_retire_ready && !lane_done_error[lane];
    assign summary_nonzero = lane_done_nonzero[lane];
    assign summary_dc = lane_done_dc[lane];
    assign summary_fire = summary_valid && summary_ready;
    assign leaf_finished = state == END_LEAF && writer_leaf_ready && !tile_error;

    av1_coeff_neighbors neighbors (
        .clk, .rst, .tile_start_valid(launch), .tile_start_ready(neighbor_init_ready),
        .tile_complete(neighbor_complete), .tile_error(neighbor_error),
        .block_start_valid(state == REQUEST_CONTEXT && writer_active && !tile_error),
        .block_start_ready(neighbor_start_ready), .block_plane, .block_x, .block_y,
        .context_valid(neighbor_context_valid), .context_ready(begin_block), .skip_context,
        .dc_sign_context(sign_context), .block_retire_valid(summary_fire),
        .block_retire_ready(neighbor_retire_ready), .retire_nonzero(summary_nonzero), .retire_dc(summary_dc)
    );

    for (genvar i = 0; i < 2; ++i) begin : transform_lane
        localparam int SIZE = i == 0 ? 32 : 16;
        localparam bit CHROMA = i != 0;
        localparam logic [5:0] FREQUENCIES = CHROMA ? 6'd10 : 6'd20;
        av1_dc_entropy_block #(.SIZE(SIZE)) engine (
            .clk, .rst,
            .border_valid(border_valid && state == ADMIT_BORDER && neighbor_context_valid &&
                          lane == CHROMA && !tile_error),
            .border_ready(lane_border_ready[i]), .top_border(top_border[8*SIZE-1:0]),
            .left_border(left_border[8*SIZE-1:0]), .top_available(block_y != 0),
            .left_available(block_x != 0), .tile_top(block_y == 0), .tile_left(block_x == 0),
            .chroma(CHROMA), .dc_sign_context(sign_context), .txb_skip_context(skip_context),
            .pixel_valid(pixel_valid && active && lane == CHROMA), .pixel_ready(lane_pixel_ready[i]),
            .samples, .dc_qindex(8'd120), .ac_qindex(8'd120), .frequency_count(FREQUENCIES),
            .block_active(), .prediction_dc(), .accepted_nonzero(),
            .recon_valid(lane_recon_valid[i]), .recon_ready(recon_ready && active && lane == CHROMA),
            .recon_x(lane_recon_x[i]), .recon_y(lane_recon_y[i]),
            .recon_pixels(lane_recon_pixels[i]), .recon_last(lane_recon_last[i]),
            .symbol_valid(lane_symbol_valid[i]), .symbol_ready(writer_symbol_ready && active && lane == CHROMA),
            .symbol_kind(lane_symbol_kind[i]), .symbol_context(lane_symbol_context[i]),
            .symbol_value(lane_symbol_value[i]), .symbol_alphabet(lane_symbol_alphabet[i]), .symbol_chroma(),
            .done_valid(lane_done_valid[i]),
            .done_ready(active && lane == CHROMA && (lane_done_error[i] || (summary_ready && neighbor_retire_ready))),
            .done_error(lane_done_error[i]), .done_nonzero(lane_done_nonzero[i]), .done_dc(lane_done_dc[i])
        );
    end

    av1_dc_camera_tile_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .tile_init_valid(launch), .tile_init_ready(writer_init_ready), .tile_enable_update,
        .coeff_block_active(writer_active), .block_x, .block_y,
        .coeff_block_finish_valid(state == END_LEAF && !tile_error),
        .coeff_block_finish_ready(writer_leaf_ready), .in_valid(active && lane_symbol_valid[lane]),
        .in_ready(writer_symbol_ready), .in_size32(!lane), .in_chroma(lane), .in_kind(lane_symbol_kind[lane]),
        .in_context(lane_symbol_context[lane]), .in_value(lane_symbol_value[lane]),
        .in_alphabet(lane_symbol_alphabet[lane]), .out_valid, .out_ready,
        .out_byte, .out_last, .tile_length, .tile_error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            block_plane <= '0;
            pixels_done <= 1'b0;
            summary_done <= 1'b0;
            fault <= 1'b0;
        end else begin
            case (state)
                IDLE: if (launch) begin
                    block_plane <= '0;
                    state <= REQUEST_CONTEXT;
                end
                REQUEST_CONTEXT: if (writer_active && neighbor_start_ready && !tile_error) state <= ADMIT_BORDER;
                ADMIT_BORDER: if (begin_block) begin
                    pixels_done <= 1'b0;
                    summary_done <= 1'b0;
                    state <= ENCODE;
                end
                ENCODE: begin
                    if (lane_done_valid[lane] && lane_done_error[lane]) fault <= 1'b1;
                    if (recon_fire) pixels_done <= 1'b1;
                    if (summary_fire) summary_done <= 1'b1;
                    if ((pixels_done || recon_fire) && (summary_done || summary_fire)) begin
                        if (block_plane == 2) begin
                            state <= END_LEAF;
                        end else begin
                            block_plane <= block_plane + 2'd1;
                            state <= REQUEST_CONTEXT;
                        end
                    end
                end
                END_LEAF: if (leaf_finished) begin
                    block_plane <= '0;
                    state <= neighbor_complete ? DRAIN : REQUEST_CONTEXT;
                end
                DRAIN: if (out_valid && out_ready && out_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
