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
    bin_t input_bin;
    logic offer,queue_ready,push,extra_valid;
    logic [8:0] extra_bin;
    // In the preissue configuration the caller presents only coded TUs.
    // Accept a TU and queue its first X context as one atomic handshake.
    assign offer = residual_idle ? (coeff_valid ? PREISSUE_X : syntax_valid) : residual_valid;
    assign push = offer && queue_ready && !reset && !picture_start;


    assign input_bin = residual_idle ?
        (PREISSUE_X && coeff_valid ?
         {2'b00, (chroma ? 6'd10 : 6'd7), coeff_first_x} :
         {syntax_kind, syntax_context, syntax_value}) :
        {1'b0, residual_bypass, residual_context, residual_value};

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
        .bin_value(residual_value), .bin_context(residual_context), .extra_valid,.extra_bin,.bin_ready(queue_ready && !picture_start)
    );
    initial assert(RESIDUAL_QP==24);
    writer_top w(.clk,.rst(reset),.start(picture_start),.ready(byte_ready),
      .valid(offer),.look(extra_valid),.a(input_bin),.b(extra_bin),
      .take(queue_ready),.two(),.v(byte_valid),.last(flush_last),.data(byte_data));
endmodule
