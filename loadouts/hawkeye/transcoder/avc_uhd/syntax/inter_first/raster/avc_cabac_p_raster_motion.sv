// Raster-order P motion with one L0 reference. The line store holds the bottom
// 4x4 motion records of the previous row, and the right edge supplies A for
// the next macroblock. Previously decoded partitions supply internal A/B/C/D.
module avc_cabac_p_raster_motion #(
    parameter int COLUMNS = 240
) (
    input  logic clk, rst, new_slice, commit_macroblock,
    input  logic [7:0] mb_x, mb_y,
    input  logic in_valid,
    output logic in_ready,
    input  logic split_8x16, split_16x8, split_8x8, skip_macroblock,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic out_valid,
    input  logic out_ready,
    output logic out_error, out_split_8x16, out_split_16x8, out_split_8x8, out_skipped,
    output logic signed [15:0] first_mvd_x, first_mvd_y, first_mv_x, first_mv_y,
    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y,
    output logic signed [15:0] third_mvd_x, third_mvd_y, third_mv_x, third_mv_y,
    output logic signed [15:0] fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y
);
    typedef enum logic [1:0] {IDLE, PREPARE, WORKER_RUN, OUTPUT} phase_t;
    typedef enum logic [1:0] {WHOLE, VERTICAL, HORIZONTAL, GRID} geometry_t;
    typedef struct packed {
        logic available;
        logic [7:0] abs_x, abs_y;
        logic signed [15:0] mv_x, mv_y;
    } motion_t;
    typedef motion_t [3:0] edge_t;
    phase_t phase;
    geometry_t geometry;
    logic [1:0] partition, last_partition;
    logic worker_ready, worker_valid, worker_error;
    logic [7:0] next_column;
    logic signed [15:0] predictor_x, predictor_y, mvd_x, mvd_y;
    logic signed [15:0] signed_mvd_x[4], signed_mvd_y[4];
    motion_t parts[4], above_right, above_left, a, b, c_candidate;
    logic c_available;
    logic signed [15:0] c_mv_x, c_mv_y;
    logic [15:0] unused_diagonal_mvd;
    logic prefer_a, prefer_b, prefer_c;
    edge_t bottom_bank[COLUMNS], top_edge, left_edge;
    int signed block_x, block_y, part_width;

    function automatic logic [7:0] magnitude(input logic signed [15:0] difference);
        logic [15:0] absolute;
        absolute = difference[15] ? 16'(-difference) : 16'(difference);
        return absolute > 70 ? 8'd70 : absolute[7:0];
    endfunction

    function automatic logic signed [15:0] median(input logic signed [15:0] x, y, z);
        if ((x <= y && y <= z) || (z <= y && y <= x)) return y;
        if ((y <= x && x <= z) || (z <= x && x <= y)) return x;
        return z;
    endfunction

    function automatic logic [1:0] part_at(input logic block_right, block_bottom);
        case (geometry)
            VERTICAL: return {1'b0, block_right};
            HORIZONTAL: return {1'b0, block_bottom};
            GRID: return {block_bottom, block_right};
            default: return 0;
        endcase
    endfunction

    function automatic motion_t neighbor(input int signed x, y);
        logic [1:0] index;
        if (y < 0) begin
            if (mb_y == 0) return '0;
            if (x < 0) return mb_x == 0 ? motion_t'('0) : above_left;
            if (x == 4) return mb_x == 8'(COLUMNS - 1) ? motion_t'('0) : above_right;
            return top_edge[2'(x)];
        end
        if (x < 0) return mb_x == 0 ? motion_t'('0) : left_edge[2'(y)];
        if (x == 4) return '0;
        index = part_at(x >= 2, y >= 2);
        return index < partition ? parts[index] : motion_t'('0);
    endfunction

    assign in_ready = !rst && phase == IDLE;
    assign out_valid = !rst && phase == OUTPUT;
    assign out_split_8x16 = geometry == VERTICAL;
    assign out_split_16x8 = geometry == HORIZONTAL;
    assign out_split_8x8 = geometry == GRID;
    assign last_partition = out_split_8x8 ? 2'd3 : geometry == WHOLE ? 2'd0 : 2'd1;
    assign next_column = mb_x == 8'(COLUMNS - 1) ? 8'd0 : mb_x + 1'b1;
    assign block_x = ((geometry == VERTICAL || geometry == GRID) && partition[0]) ? 2 : 0;
    assign block_y = ((geometry == HORIZONTAL && partition[0]) || (geometry == GRID && partition[1])) ? 2 : 0;
    assign part_width = (geometry == VERTICAL || geometry == GRID) ? 2 : 4;
    assign a = neighbor(block_x - 1, block_y);
    assign b = neighbor(block_x, block_y - 1);
    assign c_candidate = neighbor(block_x + part_width, block_y - 1);
    assign {c_available, unused_diagonal_mvd, c_mv_x, c_mv_y} =
        c_candidate.available ? c_candidate : neighbor(block_x - 1, block_y - 1);
    assign prefer_a = a.available && ((geometry == HORIZONTAL && partition[0]) || (geometry == VERTICAL && !partition[0]));
    assign prefer_b = b.available && geometry == HORIZONTAL && !partition[0];
    assign prefer_c = c_available && geometry == VERTICAL && partition[0];

    always_comb begin
        if (out_skipped && (!a.available || !b.available || (a.mv_x == 0 && a.mv_y == 0) ||
                           (b.mv_x == 0 && b.mv_y == 0))) begin
            {predictor_x, predictor_y} = '0;
        end else if (prefer_a) begin
            {predictor_x, predictor_y} = {a.mv_x, a.mv_y};
        end else if (prefer_b) begin
            {predictor_x, predictor_y} = {b.mv_x, b.mv_y};
        end else if (prefer_c) begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end else if ((a.available && b.available) || (a.available && c_available) || (b.available && c_available)) begin
            {predictor_x, predictor_y} = {median(a.mv_x, b.mv_x, c_mv_x), median(a.mv_y, b.mv_y, c_mv_y)};
        end else if (a.available) begin
            {predictor_x, predictor_y} = {a.mv_x, a.mv_y};
        end else if (b.available) begin
            {predictor_x, predictor_y} = {b.mv_x, b.mv_y};
        end else begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end
    end

    assign {first_mvd_x, first_mvd_y, first_mv_x, first_mv_y} =
        {signed_mvd_x[0], signed_mvd_y[0], parts[0].mv_x, parts[0].mv_y};
    assign {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} =
        {signed_mvd_x[1], signed_mvd_y[1], parts[1].mv_x, parts[1].mv_y};
    assign {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} =
        {signed_mvd_x[2], signed_mvd_y[2], parts[2].mv_x, parts[2].mv_y};
    assign {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} =
        {signed_mvd_x[3], signed_mvd_y[3], parts[3].mv_x, parts[3].mv_y};

    avc_cabac_mvd worker (
        .clk, .rst(rst || new_slice), .in_valid(phase == PREPARE && !out_skipped), .in_ready(worker_ready),
        .neighbor_x_sum(a.abs_x + b.abs_x), .neighbor_y_sum(a.abs_y + b.abs_y),
        .bin_req_valid, .bin_req_ready, .bin_req_mode, .bin_req_context,
        .bin_rsp_valid, .bin_rsp_ready, .bin_rsp_value, .bin_rsp_error,
        .out_valid(worker_valid), .out_ready(phase == WORKER_RUN), .out_error(worker_error), .mvd_x, .mvd_y
    );

    always_ff @(posedge clk) begin
        if (rst || new_slice) begin
            phase <= IDLE;
        end else begin
            if (commit_macroblock) begin
                // Save the above-left record before overwriting this column.
                above_left <= top_edge[3];
                top_edge <= bottom_bank[next_column];
                above_right <= next_column == 8'(COLUMNS - 1) ? motion_t'('0) : bottom_bank[next_column + 1'b1][0];
                for (int cell_id = 0; cell_id < 4; cell_id++) begin
                    bottom_bank[mb_x][cell_id] <= parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= parts[part_at(1'b1, cell_id >= 2)];
                end
            end
            case (phase)
                IDLE: if (in_valid) begin
                    geometry <= split_8x8 ? GRID : split_16x8 ? HORIZONTAL : split_8x16 ? VERTICAL : WHOLE;
                    partition <= 0;
                    out_skipped <= skip_macroblock;
                    out_error <= 0;
                    for (int part = 0; part < 4; part++)
                        {parts[part], signed_mvd_x[part], signed_mvd_y[part]} <= '0;
                    phase <= PREPARE;
                end
                PREPARE: if (out_skipped) begin
                    parts[0] <= {1'b1, 8'd0, 8'd0, predictor_x, predictor_y};
                    phase <= OUTPUT;
                end else if (worker_ready) begin
                    phase <= WORKER_RUN;
                end
                WORKER_RUN: if (worker_valid) begin
                    {signed_mvd_x[partition], signed_mvd_y[partition]} <= {mvd_x, mvd_y};
                    parts[partition] <= {1'b1, magnitude(mvd_x), magnitude(mvd_y), predictor_x + mvd_x, predictor_y + mvd_y};
                    out_error <= worker_error;
                    if (worker_error || partition == last_partition) begin
                        phase <= OUTPUT;
                    end else begin
                        partition <= partition + 1'b1;
                        phase <= PREPARE;
                    end
                end
                OUTPUT: if (out_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
