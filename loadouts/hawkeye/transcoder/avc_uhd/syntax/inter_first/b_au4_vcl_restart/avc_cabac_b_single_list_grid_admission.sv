// Admit the whole 8x8 single-list B grids used by the original Sony stream.
module avc_cabac_b_single_list_grid_admission (
    input  logic sub_retire, sub_error, unweighted, single_active_l0, single_active_l1,
    input  logic [15:0] sub_types, sub_widths, sub_heights,
    input  logic [11:0] sub_counts, sub_modes,
    output logic grid_start, grid_uses_l0
);
    logic whole_grid, grid_uses_l1;

    assign whole_grid = sub_widths == 16'h8888 && sub_heights == 16'h8888 && sub_counts == 12'h249;
    assign grid_uses_l0 = single_active_l0 && sub_types == 16'h1111 && sub_modes == 12'h249;
    assign grid_uses_l1 = single_active_l1 && sub_types == 16'h2222 && sub_modes == 12'h492;
    assign grid_start = sub_retire && !sub_error && unweighted && whole_grid && (grid_uses_l0 || grid_uses_l1);
endmodule
