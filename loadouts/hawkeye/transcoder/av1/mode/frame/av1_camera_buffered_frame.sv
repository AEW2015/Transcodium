// Two addressed NV12 tile encoders and the q120 low-overhead AV1 Frame OBU.
module av1_camera_buffered_frame (
    input  logic clk, rst,
    input  logic frame_start_valid,
    output logic frame_start_ready,
    input  logic [6:0] order_hint,
    input  logic disable_frame_end_update_cdf,
    input  logic context_update_tile_id,
    input  logic [2:0] loop_filter_sharpness,
    input  logic loop_filter_delta_enabled,

    output logic [1:0] mem_req_valid,
    input  logic [1:0] mem_req_ready,
    output logic [21:0] mem_req_address[2],
    input  logic [1:0] mem_rsp_valid,
    output logic [1:0] mem_rsp_ready,
    input  logic [63:0] mem_rsp_data[2],

    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input  logic frame_done_ready,
    output logic frame_error
);
    typedef enum logic [1:0] {IDLE, WAIT_TILES, DRAIN_FRAME} state_t;
    state_t state;
    logic start_frame, start_assembler, assembler_ready, assembler_error, prefix_start_ready, prefix_error;
    logic prefix_valid, prefix_ready;
    logic [7:0] prefix_bytes, prefix_byte;
    logic [1:0] tile_init_ready, tile_valid, tile_ready, tile_last, tile_error;
    logic [7:0] tile_byte[2];
    logic [15:0] tile_length[2];

    assign frame_error = prefix_error || assembler_error || (|tile_error);
    assign frame_start_ready = !rst && state == IDLE && assembler_ready && prefix_start_ready && (&tile_init_ready);
    assign start_frame = frame_start_valid && frame_start_ready;
    assign start_assembler = state == WAIT_TILES && prefix_valid && (&tile_valid) && !(|tile_error) && !prefix_error;

    av1_camera_frame_prefix prefix (
        .clk, .rst, .start_valid(start_frame), .start_ready(prefix_start_ready), .base_qindex(8'd120),
        .order_hint, .disable_cdf_update(1'b0), .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_y_vertical(6'd0), .loop_filter_y_horizontal(6'd0), .loop_filter_u(6'd0), .loop_filter_v(6'd0),
        .loop_filter_sharpness, .loop_filter_delta_enabled, .reduced_tx_set(1'b1),
        .prefix_bytes, .out_valid(prefix_valid), .out_ready(prefix_ready), .out_byte(prefix_byte), .out_last(),
        .done_valid(), .done_ready(state == DRAIN_FRAME), .prefix_error
    );

    for (genvar t = 0; t < 2; ++t) begin : tiles
        logic [4:0] block_x;
        logic [5:0] block_y;
        logic [2:0] pixel_valid, pixel_ready;
        logic [31:0] samples[3];
        av1_camera_nv12_source #(.RIGHT_TILE(t != 0)) source (
            .clk, .rst, .frame_start(start_frame), .block_x, .block_y, .pixel_ready, .pixel_valid, .samples,
            .req_valid(mem_req_valid[t]), .req_ready(mem_req_ready[t]), .req_address(mem_req_address[t]),
            .rsp_valid(mem_rsp_valid[t]), .rsp_ready(mem_rsp_ready[t]), .rsp_data(mem_rsp_data[t])
        );
        av1_camera_buffered_autoborders engine (
            .clk, .rst, .tile_init_valid(start_frame), .tile_init_ready(tile_init_ready[t]),
            .tile_enable_update(1'b1), .block_x, .block_y, .pixel_valid, .pixel_ready, .samples,
            .recon_valid(), .recon_ready(3'b111), .recon_x(), .recon_y(), .recon_pixels(), .recon_last(),
            .summary_valid(), .summary_ready(3'b111), .summary_nonzero(), .summary_dc(),
            .out_valid(tile_valid[t]), .out_ready(tile_ready[t]), .out_byte(tile_byte[t]), .out_last(tile_last[t]),
            .tile_length(tile_length[t]), .tile_error(tile_error[t])
        );
    end

    av1_two_tile_obu assemble (
        .clk, .rst, .start_valid(start_assembler), .start_ready(assembler_ready), .prefix_bytes,
        .tile0_bytes(tile_length[0]), .tile1_bytes(tile_length[1]), .prefix_valid, .prefix_ready, .prefix_byte,
        .tile0_valid(tile_valid[0]), .tile0_ready(tile_ready[0]), .tile0_byte(tile_byte[0]), .tile0_last(tile_last[0]),
        .tile1_valid(tile_valid[1]), .tile1_ready(tile_ready[1]), .tile1_byte(tile_byte[1]), .tile1_last(tile_last[1]),
        .out_valid, .out_ready, .out_byte, .out_last, .done_valid(frame_done_valid),
        .done_ready(frame_done_ready), .frame_error(assembler_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (start_frame) state <= WAIT_TILES;
                WAIT_TILES: if (start_assembler && assembler_ready) state <= DRAIN_FRAME;
                DRAIN_FRAME: if (frame_done_valid && frame_done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
