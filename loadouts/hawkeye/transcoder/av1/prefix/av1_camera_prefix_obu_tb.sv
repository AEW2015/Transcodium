// Test-only handshake join for the generated prefix and captured tile bytes.
module av1_camera_prefix_obu_tb (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [7:0] base_qindex,
    input  logic [6:0] order_hint,
    input  logic disable_cdf_update, disable_frame_end_update_cdf,
    input  logic context_update_tile_id,
    input  logic [5:0] loop_filter_y_vertical, loop_filter_y_horizontal,
    input  logic [5:0] loop_filter_u, loop_filter_v,
    input  logic [2:0] loop_filter_sharpness,
    input  logic loop_filter_delta_enabled, reduced_tx_set,
    input  logic [15:0] tile0_bytes, tile1_bytes,
    input  logic tile0_valid, tile1_valid,
    output logic tile0_ready, tile1_ready,
    input  logic [7:0] tile0_byte, tile1_byte,
    input  logic tile0_last, tile1_last,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic done_valid,
    input  logic done_ready,
    output logic frame_error
);
    logic busy, assembler_started, prefix_start_ready, assembler_start_valid, assembler_start_ready;
    logic prefix_valid, prefix_ready, prefix_done_valid;
    logic [7:0] prefix_bytes, prefix_byte;
    logic [15:0] saved_tile0_bytes, saved_tile1_bytes;

    assign start_ready = !busy && prefix_start_ready;
    assign assembler_start_valid = busy && !assembler_started && (prefix_valid || prefix_done_valid);

    av1_camera_frame_prefix generator (
        .clk, .rst, .start_valid(start_valid && !busy), .start_ready(prefix_start_ready),
        .base_qindex, .order_hint, .disable_cdf_update, .disable_frame_end_update_cdf,
        .context_update_tile_id, .loop_filter_y_vertical, .loop_filter_y_horizontal, .loop_filter_u, .loop_filter_v,
        .loop_filter_sharpness, .loop_filter_delta_enabled, .reduced_tx_set,
        .prefix_bytes, .out_valid(prefix_valid), .out_ready(prefix_ready), .out_byte(prefix_byte), .out_last(),
        .done_valid(prefix_done_valid), .done_ready(assembler_started), .prefix_error()
    );

    av1_two_tile_obu assembler (
        .clk, .rst, .start_valid(assembler_start_valid), .start_ready(assembler_start_ready),
        .prefix_bytes, .tile0_bytes(saved_tile0_bytes), .tile1_bytes(saved_tile1_bytes),
        .prefix_valid, .prefix_ready, .prefix_byte, .tile0_valid, .tile0_ready, .tile0_byte, .tile0_last,
        .tile1_valid, .tile1_ready, .tile1_byte, .tile1_last, .out_valid, .out_ready, .out_byte, .out_last,
        .done_valid, .done_ready, .frame_error
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            busy <= 1'b0;
            assembler_started <= 1'b0;
        end else if (start_valid && start_ready) begin
            busy <= 1'b1;
            assembler_started <= 1'b0;
            saved_tile0_bytes <= tile0_bytes;
            saved_tile1_bytes <= tile1_bytes;
        end else if (assembler_start_valid && assembler_start_ready) begin
            assembler_started <= 1'b1;
        end else if (done_valid && done_ready) begin
            busy <= 1'b0;
        end
    end
endmodule
