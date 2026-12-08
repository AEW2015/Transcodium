// Select the causal H.264 prediction samples for TL, TR, BL, and BR 8x8 blocks.
module avc_uhd_intra8_block_edges (
    input logic [1:0] block_index,
    input logic above_available, above_right_available, above_left_available, west_available,
    input logic [127:0] above, west,
    input logic [63:0] above_right,
    input logic [7:0] above_left,
    input logic [127:0] internal_above, internal_west,
    input logic [7:0] internal_corner,

    output logic top_available, top_right_available, left_available, corner_available,
    output logic [127:0] top_edge,
    output logic [63:0] left_edge,
    output logic [7:0] corner
);
    always_comb begin
        case (block_index)
            0: begin
                top_available = above_available;
                top_right_available = above_available;
                left_available = west_available;
                corner_available = above_left_available;
                top_edge = above;
                left_edge = west[63:0];
                corner = above_left;
            end
            1: begin
                top_available = above_available;
                top_right_available = above_right_available;
                left_available = 1;
                corner_available = above_available;
                top_edge = {above_right, above[127:64]};
                left_edge = internal_west[63:0];
                corner = above[63:56];
            end
            2: begin
                top_available = 1;
                top_right_available = 1;
                left_available = west_available;
                corner_available = west_available;
                top_edge = internal_above;
                left_edge = west[127:64];
                corner = west[63:56];
            end
            default: begin
                top_available = 1;
                // The next macroblock on the active row has no reconstructed pixels yet.
                top_right_available = 0;
                left_available = 1;
                corner_available = 1;
                top_edge = {64'd0, internal_above[127:64]};
                left_edge = internal_west[127:64];
                corner = internal_corner;
            end
        endcase
    end
endmodule
