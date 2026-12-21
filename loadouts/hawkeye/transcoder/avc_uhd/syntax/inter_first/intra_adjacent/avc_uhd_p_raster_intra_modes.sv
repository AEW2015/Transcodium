// Save decoded prediction modes at the right and bottom of a P-slice macroblock.
module avc_uhd_p_raster_intra_modes #(
    parameter int COLUMNS = 240
) (
    input  logic        clk, reset, new_slice, begin_mb,
    input  logic [7:0]  mb_x, mb_y,
    input  logic        inter_commit, intra_commit,
    input  logic [15:0] intra_right_modes, intra_bottom_modes,
    input  logic [1:0]  intra_chroma_mode,
    output logic [15:0] left_luma_modes, top_luma_modes,
    output logic        left_nonzero_chroma, top_nonzero_chroma
);
    typedef struct packed {
        logic [15:0] luma;
        logic nonzero_chroma;
    } mode_edge_t;
    localparam mode_edge_t INTER_MODES = {16'h2222, 1'b0};
    mode_edge_t above_line[COLUMNS], left_modes, top_modes;
    mode_edge_t right_intra, bottom_intra;

    assign right_intra = {intra_right_modes, intra_chroma_mode != 0};
    assign bottom_intra = {intra_bottom_modes, intra_chroma_mode != 0};
    assign left_luma_modes = mb_x == 0 ? INTER_MODES.luma : left_modes.luma;
    assign left_nonzero_chroma = mb_x != 0 && left_modes.nonzero_chroma;
    assign top_luma_modes = top_modes.luma;
    assign top_nonzero_chroma = top_modes.nonzero_chroma;

    always_ff @(posedge clk) begin
        if (reset || new_slice) begin
            left_modes <= INTER_MODES;
            top_modes <= INTER_MODES;
        end else begin
            if (begin_mb) top_modes <= mb_y == 0 ? INTER_MODES : above_line[mb_x];
            if (inter_commit || intra_commit) begin
                left_modes <= intra_commit ? right_intra : INTER_MODES;
                above_line[mb_x] <= intra_commit ? bottom_intra : INTER_MODES;
            end
        end
    end
endmodule
