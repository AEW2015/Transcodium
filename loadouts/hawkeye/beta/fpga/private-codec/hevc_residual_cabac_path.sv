// Exclusive syntax and coefficient inputs share one HEVC slice writer.
// The caller holds the next syntax command until the current TU finishes.
module p4v2_hevc_residual_cabac_path #(parameter int RESIDUAL_QP = 24, parameter bit PREISSUE_X = 0) (
    input  logic clk, reset, picture_start,
    input  logic syntax_valid,
    input  logic [1:0] syntax_kind,
    input  logic [5:0] syntax_context,
    input  logic syntax_value,
    output logic syntax_ready,
    input  logic coeff_valid, chroma, coeff_first_x,
    input  logic [255:0] levels,
    output logic coeff_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic flush_last
);
    logic residual_idle, residual_valid, residual_bypass, residual_value;
    logic [5:0] residual_context;
    logic writer_ready;
    typedef struct packed {
        logic [1:0] kind;
        logic [5:0] bin_index;
        logic value;
    } bin_t;
    bin_t head, tail, input_bin;
    logic [1:0] queue_count;
    logic offer, queue_ready, push, pop;

    assign queue_ready = queue_count != 2;
    // In the preissue configuration the caller presents only coded TUs.
    // Accept a TU and queue its first X context as one atomic handshake.
    assign offer = residual_idle ? (coeff_valid ? PREISSUE_X : syntax_valid) : residual_valid;
    assign push = offer && queue_ready && !reset && !picture_start;
    assign pop = writer_ready && queue_count != 0 && !reset && !picture_start;

    assign input_bin = residual_idle ?
        (PREISSUE_X && coeff_valid ?
         {2'b00, (chroma ? 6'd10 : 6'd7), coeff_first_x} :
         {syntax_kind, syntax_context, syntax_value}) :
        {1'b0, residual_bypass, residual_context, residual_value};

    // The CABAC writer always sees the registered head. A simultaneous
    // pop and push at occupancy one replaces the head on the same edge.
    always_ff @(posedge clk) begin
        if (reset || picture_start) begin
            queue_count <= 0;
        end else begin
            if (pop && queue_count == 2)
                head <= tail;
            else if (push && (queue_count == 0 || pop))
                head <= input_bin;

            if (push && queue_count == 1 && !pop)
                tail <= input_bin;

            case ({push, pop})
                2'b10: queue_count <= queue_count + 1'b1;
                2'b01: queue_count <= queue_count - 1'b1;
                default: begin end
            endcase
        end
    end

    assign coeff_ready = residual_idle && !picture_start && (!PREISSUE_X || queue_ready);
`ifndef SYNTHESIS
    always_ff @(posedge clk) if (PREISSUE_X && coeff_valid && coeff_ready) begin
        assert(push && |levels);
    end
`endif
    assign syntax_ready = coeff_ready && !coeff_valid && queue_ready;

    p4v2_hevc_residual_4x4_bins #(.PACKED_BYPASS(1), .PREISSUE_X(PREISSUE_X)) residual (
        .clk, .reset, .block_valid(coeff_valid && coeff_ready), .chroma, .levels,
        .block_ready(residual_idle), .bin_valid(residual_valid), .bin_bypass(residual_bypass),
        .bin_value(residual_value), .bin_context(residual_context), .bin_ready(queue_ready && !picture_start)
    );
    p4v2_hevc_cabac_writer #(.INTRA_4X4_RESIDUAL(1), .RESIDUAL_QP(RESIDUAL_QP), .PACKED_BYPASS(1)) writer (
        .clk, .reset, .picture_start, .picture_predicted(1'b0), .restart(1'b0),
        .bin_valid(queue_count != 0 && !picture_start),
        .bin_ready(writer_ready),
        .bin_kind(head.kind),
        .bin_context(head.bin_index),
        .bin_value(head.value),
        .byte_valid, .byte_ready, .byte_data, .flush_last
    );
endmodule
