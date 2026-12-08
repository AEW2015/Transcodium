module avc_cabac_context_init (
    input  logic signed [7:0] coeff_m,
    input  logic signed [7:0] coeff_n,
    input  logic signed [6:0] slice_qpy,
    output logic        [5:0] context_state,
    output logic              context_mps
);
    logic signed [6:0]  qp;
    logic signed [13:0] product, unclipped_state;
    logic        [6:0]  pre_context_state;

    // H.264 section 9.3.1.1, equation (9-5). Signed shift rounds toward -infinity.
    assign qp = slice_qpy < 7'sd0 ? 7'sd0 : slice_qpy > 7'sd51 ? 7'sd51 : slice_qpy;
    assign product = coeff_m * qp;
    assign unclipped_state = (product >>> 4) + 14'(coeff_n);
    assign pre_context_state = unclipped_state < 14'sd1 ? 7'd1 :
                               unclipped_state > 14'sd126 ? 7'd126 : unclipped_state[6:0];
    assign context_mps = pre_context_state[6];
    assign context_state = context_mps ? pre_context_state[5:0] : ~pre_context_state[5:0];
endmodule
