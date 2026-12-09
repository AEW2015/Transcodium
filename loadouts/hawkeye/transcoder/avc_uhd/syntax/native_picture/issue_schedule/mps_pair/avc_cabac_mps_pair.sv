module avc_cabac_mps_pair (
    // Request only when the syntax scheduler has both regular-bin contexts.
    input  logic       pair_request,
    input  logic [8:0] cod_range,
    input  logic [8:0] cod_offset,
    input  logic [5:0] first_state,
    input  logic       first_mps,
    input  logic [5:0] second_state,
    input  logic       second_mps,
    input  logic       same_context,

    // Qualifies both responses. On fallback, keep the serial decoder state.
    output logic       pair_valid,
    output logic       first_bin,
    output logic [5:0] first_next_state,
    output logic       first_next_mps,
    output logic       second_bin,
    output logic [5:0] second_next_state,
    output logic       second_next_mps,
    // Raw second-bin result for the existing renormalization path.
    output logic [8:0] next_range,
    output logic [8:0] next_offset,
    output logic       second_needs_renorm
);
    `include "avc_cabac_tables.svh"

    logic [7:0] first_lps, second_lps [0:3];
    logic [8:0] range_above_offset, first_mps_range;
    logic [8:0] both_lps [0:3];
    logic [5:0] second_decode_state;
    logic       second_decode_mps;
    logic [1:0] second_quadrant;
    logic [3:0] second_is_mps;
    logic       selected_is_mps;
    logic [8:0] selected_lps_sum;

    assign first_lps = RANGE_LPS[first_state][cod_range[7:6]];
    assign first_mps_range = cod_range - {1'b0, first_lps};
    assign range_above_offset = cod_range - cod_offset;
    assign pair_valid = pair_request && cod_range[8] && cod_range != 9'd511 &&
                        cod_offset < cod_range && range_above_offset > {1'b0, first_lps} && first_mps_range >= 9'd256;

    assign first_bin = first_mps;
    assign first_next_state = first_state < 6'd62 ? first_state + 6'd1 : first_state;
    assign first_next_mps = first_mps;
    assign second_decode_state = same_context ? first_next_state : second_state;
    assign second_decode_mps = same_context ? first_next_mps : second_mps;

    // Each decision compares the original range headroom to two LPS widths.
    // The updated first range selects an already-computed quadrant result.
    for (genvar q = 0; q < 4; q++) begin : quadrants
        assign second_lps[q] = RANGE_LPS[second_decode_state][q];
        assign both_lps[q] = {1'b0, first_lps} + {1'b0, second_lps[q]};
        assign second_is_mps[q] = range_above_offset > both_lps[q];
    end
    assign second_quadrant = first_mps_range[7:6];
    assign selected_is_mps = second_is_mps[second_quadrant];
    assign selected_lps_sum = both_lps[second_quadrant];

    assign second_bin = second_decode_mps ^ !selected_is_mps;
    assign second_next_state = !selected_is_mps ? TRANS_LPS[second_decode_state] :
                               (second_decode_state < 6'd62 ? second_decode_state + 6'd1 : second_decode_state);
    assign second_next_mps = second_decode_mps ^ (!selected_is_mps && second_decode_state == 6'd0);
    assign next_range = selected_is_mps ? cod_range - selected_lps_sum : {1'b0, second_lps[second_quadrant]};
    assign next_offset = selected_is_mps ? cod_offset : selected_lps_sum - range_above_offset;
    assign second_needs_renorm = !next_range[8];
endmodule
