// Byte-aligned uncompressed keyframe header and two-tile group prefix.
module av1_camera_frame_prefix (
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
    output logic [7:0] prefix_bytes,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic done_valid,
    input  logic done_ready,
    output logic prefix_error
);
    localparam int PREFIX_BITS = 80;
    typedef enum logic [1:0] {IDLE, SEND_PREFIX, DONE} stage_t;
    stage_t stage;

    logic [PREFIX_BITS-1:0] frame_bits, emit_bits;
    logic [6:0] frame_bit_count;
    logic [7:0] byte_count, remaining;
    logic chroma_filter_present, valid_configuration;

    assign chroma_filter_present = loop_filter_y_vertical != 0 || loop_filter_y_horizontal != 0;
    assign valid_configuration = base_qindex != 0 &&
        (chroma_filter_present || (loop_filter_u == 0 && loop_filter_v == 0));

    always_comb begin
        // Companion sequence header permits screen tools, carries seven order
        // hint bits, and defines the 1920x1080 frame geometry and 64x64 SBs.
        frame_bits = PREFIX_BITS'({1'b0, 2'b00, 1'b1, disable_cdf_update,
                                  1'b0, 1'b0, order_hint, 1'b0});
        frame_bit_count = 7'd15;
        if (!disable_cdf_update) begin
            frame_bits = (frame_bits << 1) | PREFIX_BITS'(disable_frame_end_update_cdf);
            frame_bit_count = frame_bit_count + 7'd1;
        end

        // Uniform 2x1 tiling, two bytes for tile_size_minus_1, no qindex deltas,
        // no quantization matrices, segmentation or per-superblock delta Q.
        frame_bits = (frame_bits << 21) | PREFIX_BITS'({1'b1, 2'b10, 1'b0, context_update_tile_id,
                                                       2'b01, base_qindex, 6'b0});
        frame_bit_count = frame_bit_count + 7'd21;

        frame_bits = (frame_bits << 12) | PREFIX_BITS'({loop_filter_y_vertical, loop_filter_y_horizontal});
        frame_bit_count = frame_bit_count + 7'd12;
        if (chroma_filter_present) begin
            frame_bits = (frame_bits << 12) | PREFIX_BITS'({loop_filter_u, loop_filter_v});
            frame_bit_count = frame_bit_count + 7'd12;
        end
        frame_bits = (frame_bits << 4) | PREFIX_BITS'({loop_filter_sharpness, loop_filter_delta_enabled});
        frame_bit_count = frame_bit_count + 7'd4;
        if (loop_filter_delta_enabled) begin
            frame_bits = frame_bits << 1;   // Retain the default loop-filter deltas.
            frame_bit_count = frame_bit_count + 7'd1;
        end

        // TX_MODE_LARGEST. The zero suffix also covers byte alignment followed
        // by a one-byte tile-group header whose start/end-present flag is zero.
        frame_bits = (frame_bits << 2) | PREFIX_BITS'({1'b0, reduced_tx_set});
        frame_bit_count = frame_bit_count + 7'd2;
        byte_count = (({1'b0, frame_bit_count} + 8'd7) >> 3) + 8'd1;
    end

    assign start_ready = !rst && stage == IDLE;
    assign out_valid = !rst && stage == SEND_PREFIX;
    assign out_byte = emit_bits[PREFIX_BITS-1 -: 8];
    assign out_last = out_valid && remaining == 1;
    assign done_valid = !rst && stage == DONE;

    always_ff @(posedge clk) begin
        if (rst) begin
            stage <= IDLE;
            prefix_bytes <= 0;
            prefix_error <= 0;
        end else if (start_valid && start_ready) begin
            prefix_error <= !valid_configuration;
            prefix_bytes <= valid_configuration ? byte_count : 8'd0;
            remaining <= byte_count;
            emit_bits <= frame_bits << (7'(PREFIX_BITS) - frame_bit_count);
            stage <= valid_configuration ? SEND_PREFIX : DONE;
        end else if (out_valid && out_ready) begin
            emit_bits <= emit_bits << 8;
            remaining <= remaining - 8'd1;
            if (out_last) stage <= DONE;
        end else if (done_valid && done_ready) begin
            stage <= IDLE;
        end
    end
endmodule
