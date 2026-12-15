    // Only DC is used for keyframes. A sum is sufficient for every edge.
    // Commit follows the last reconstructed row. Lookup is always later,
    // even when two adjacent blocks use the same entry.
    (* ram_style = "distributed" *) logic [11:0] north [0:511];
    (* ram_style = "distributed" *) logic [11:0] west [0:15];
    logic [11:0] above_sum, left_sum, bottom_sum, right_sum;
    wire [8:0] top_slot = {plane,block_x[10:4]};
    wire [3:0] side_slot = {plane,block_y[5:4]};
    always_ff @(posedge clk) begin
        if (edge_commit && key) begin
            north[top_slot] <= bottom_sum;
            west[side_slot] <= right_sum;
        end
        if (state == LOOKUP_EDGES) begin
            above_sum <= above_available ? north[top_slot] : 0;
            left_sum <= left_available ? west[side_slot] : 0;
        end
    end

    // Both lane names are aliases while the plane is active. This keeps the
    // original single-column control and error/return handshakes intact.
    logic start_ok, done, good, coeff_valid, recon_valid;
    logic [3:0] col, row;
    logic [31:0] reconstruction;
    logic [287:0] levels;
    assign worker_start_ready = {2{start_ok}};
    assign worker_result_valid = {2{done}};
    assign worker_result_good = {2{good}};
    assign worker_write_valid = {2{recon_valid}};
    assign worker_level_valid = {2{coeff_valid}};
    assign worker_levels = {2{levels}};
    assign worker_word = {2{reconstruction}};
    assign worker_col = {2{col}};
    assign worker_row = {2{row}};
    av1_block_recon_ddr worker (
        .clk, .reset, .start_valid(state == START_PLANE), .start_ready(start_ok),
        .source_address(source_base + (chroma ? uv_offset : y_offset)),
        .chroma, .inter(!key), .dc_pixel,
        .round_dc, .round_ac, .quant_dc, .quant_ac, .dequant_dc, .dequant_ac,
        .read_valid, .read_ready, .read_address, .response_valid, .response_ready,
        .response_error, .response_source_pixels, .response_reference_pixels,
        .write_valid(recon_valid), .write_ready(recon_ready), .write_word(reconstruction),
        .write_col(col), .write_row(row), .level_valid(coeff_valid), .level_ready,
        .level_values(levels), .result_valid(done), .result_good(good),
        .result_ready(worker_done), .bottom_sum, .right_sum
    );
