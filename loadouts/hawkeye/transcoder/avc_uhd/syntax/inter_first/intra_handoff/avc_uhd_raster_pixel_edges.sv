// Retire reconstructed 4:2:0 pixels into the current-picture intra edge store.
module avc_uhd_raster_pixel_edges #(
    parameter int COLUMNS = 240
) (
    input  logic         clk, reset,
    input  logic         begin_mb,
    input  logic [7:0]   mb_x, mb_y,
    input  logic         pixel_valid,
    input  logic [3:0]   pixel_index,
    input  logic [511:0] pixels,
    output logic         above_available, west_available, above_right_available,
    output logic [127:0] above_luma, west_luma,
    output logic [63:0]  above_right_luma, above_cb, above_cr, west_cb, west_cr,
    output logic [7:0]   corner_luma, corner_cb, corner_cr
);
    typedef struct packed {
        logic [127:0] luma;
        logic [63:0] cb, cr;
    } edge_t;

    edge_t line [COLUMNS];
    edge_t top, bottom, right_edge, west;
    logic [7:0] x;
    logic [7:0] stored_luma, stored_cb, stored_cr;
    logic commit_pending;

    assign above_luma = top.luma;
    assign above_cb = top.cb;
    assign above_cr = top.cr;
    assign west_luma = west.luma;
    assign west_cb = west.cb;
    assign west_cr = west.cr;

    always_ff @(posedge clk) begin
        if (reset) begin
            x <= 0;
            commit_pending <= 0;
            above_available <= 0;
            west_available <= 0;
            above_right_available <= 0;
            top <= '0;
            above_right_luma <= '0;
            west <= '0;
            bottom <= '0;
            right_edge <= '0;
            {stored_luma, stored_cb, stored_cr, corner_luma, corner_cb, corner_cr} <= '0;
        end else begin
            commit_pending <= pixel_valid && pixel_index == 11;
            if (begin_mb) begin
                x <= mb_x;
                above_available <= mb_y != 0;
                west_available <= mb_x != 0;
                above_right_available <= mb_y != 0 && mb_x < 8'(COLUMNS - 1);
                top <= mb_y != 0 ? line[mb_x] : '0;
                above_right_luma <= mb_y != 0 && mb_x < 8'(COLUMNS - 1) ? line[mb_x + 8'd1].luma[63:0] : '0;
                {corner_luma, corner_cb, corner_cr} <= mb_x != 0 && mb_y != 0 ?
                    (commit_pending ? {top.luma[127:120], top.cb[63:56], top.cr[63:56]} :
                     {stored_luma, stored_cb, stored_cr}) : '0;
                if (mb_x == 0) west <= '0;
            end
            if (pixel_valid) begin
                case (pixel_index)
                    2: bottom.luma[63:0] <= pixels[448+:64];
                    3: bottom.luma[127:64] <= pixels[448+:64];
                    6: bottom.cb[31:0] <= pixels[96+:32];
                    7: bottom.cb[63:32] <= pixels[96+:32];
                    10: bottom.cr[31:0] <= pixels[96+:32];
                    11: bottom.cr[63:32] <= pixels[96+:32];
                    default: ;
                endcase
                for (int row = 0; row < 8; row++) begin
                    if (pixel_index == 1) right_edge.luma[8 * row+:8] <= pixels[8 * (8 * row + 7)+:8];
                    if (pixel_index == 3) right_edge.luma[8 * (row + 8)+:8] <= pixels[8 * (8 * row + 7)+:8];
                end
                for (int row = 0; row < 4; row++) begin
                    if (pixel_index == 5) right_edge.cb[8 * row+:8] <= pixels[8 * (4 * row + 3)+:8];
                    if (pixel_index == 7) right_edge.cb[8 * (row + 4)+:8] <= pixels[8 * (4 * row + 3)+:8];
                    if (pixel_index == 9) right_edge.cr[8 * row+:8] <= pixels[8 * (4 * row + 3)+:8];
                    if (pixel_index == 11) right_edge.cr[8 * (row + 4)+:8] <= pixels[8 * (4 * row + 3)+:8];
                end
            end
            if (commit_pending) begin
                line[x] <= bottom;
                west <= right_edge;
                {stored_luma, stored_cb, stored_cr} <= {top.luma[127:120], top.cb[63:56], top.cr[63:56]};
            end
        end
    end
endmodule
