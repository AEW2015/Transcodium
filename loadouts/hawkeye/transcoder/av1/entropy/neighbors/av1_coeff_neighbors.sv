// Coefficient contexts for the fixed square-transform tile profile.
module av1_coeff_neighbors #(
    parameter int BLOCK_COLUMNS = 30,
    parameter int BLOCK_ROWS = 34,
    parameter bit CROPPED_BOTTOM = BLOCK_COLUMNS == 30 && BLOCK_ROWS == 34,
    localparam int X_BITS = BLOCK_COLUMNS < 2 ? 1 : $clog2(BLOCK_COLUMNS),
    localparam int Y_BITS = BLOCK_ROWS < 2 ? 1 : $clog2(BLOCK_ROWS)
) (
    input  logic clk, rst,
    input  logic tile_start_valid,
    output logic tile_start_ready,
    output logic tile_complete, tile_error,

    input  logic block_start_valid,
    output logic block_start_ready,
    input  logic [1:0] block_plane,
    input  logic [X_BITS-1:0] block_x,
    input  logic [Y_BITS-1:0] block_y,

    output logic context_valid,
    input  logic context_ready,
    output logic [3:0] skip_context,
    output logic [1:0] dc_sign_context,

    input  logic block_retire_valid,
    output logic block_retire_ready,
    input  logic retire_nonzero,
    input  logic signed [20:0] retire_dc
);
    typedef enum logic [2:0] {IDLE, EXPECT_BLOCK, CONTEXT, RETIRE, FAULT} phase_t;
    typedef struct packed {
        logic nonzero;
        logic signed [1:0] sign;
    } neighbor_t;

    localparam logic [X_BITS-1:0] LAST_X = X_BITS'(BLOCK_COLUMNS-1);
    localparam logic [Y_BITS-1:0] LAST_Y = Y_BITS'(BLOCK_ROWS-1);
    localparam bit VALID_SHAPE = BLOCK_COLUMNS >= 2 && BLOCK_ROWS >= 2 && BLOCK_COLUMNS % 2 == 0 && BLOCK_ROWS % 2 == 0;

    phase_t phase;
    neighbor_t above[3][BLOCK_COLUMNS];
    neighbor_t left[3][2];
    neighbor_t above_value, left_value, written_value;
    logic [X_BITS-1:0] expected_x[3], saved_x;
    logic [Y_BITS-1:0] expected_y[3], saved_y;
    logic [1:0] saved_plane;
    logic [2:0] finished;
    logic coord_valid, last_block;
    logic signed [2:0] sign_sum;

    assign tile_start_ready = !rst && (phase == IDLE || phase == FAULT);
    assign block_start_ready = !rst && phase == EXPECT_BLOCK;
    assign context_valid = !rst && phase == CONTEXT;
    assign block_retire_ready = !rst && phase == RETIRE;
    assign tile_error = !rst && phase == FAULT;
    assign last_block = saved_x == LAST_X && saved_y == LAST_Y;
    assign written_value.nonzero = retire_nonzero;
    assign written_value.sign = retire_dc < 0 ? -2'sd1 : retire_dc > 0 ? 2'sd1 : 2'sd0;
    // At the 1080p bottom the left neighbor contributes 6 of 8 luma
    // entries, or 3 of 4 chroma entries. The complete above edge wins
    // when signs oppose. Missing neighbors still contribute zero.
    assign sign_sum = CROPPED_BOTTOM && block_y == LAST_Y && above_value.sign != 0
        ? 3'($signed(above_value.sign))
        : 3'($signed(above_value.sign)) + 3'($signed(left_value.sign));

    always_comb begin
        coord_valid = 0;
        above_value = '0;
        left_value = '0;
        if (block_plane < 2'd3) begin
            coord_valid = !finished[block_plane] && block_x == expected_x[block_plane] && block_y == expected_y[block_plane];
            if (coord_valid && block_y != 0) above_value = above[block_plane][block_x];
            if (coord_valid && block_x != 0) left_value = left[block_plane][block_y[0]];
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            tile_complete <= 0;
        end else if (tile_start_valid && tile_start_ready) begin
            for (int plane = 0; plane < 3; ++plane) begin
                expected_x[plane] <= '0;
                expected_y[plane] <= '0;
            end
            finished <= '0;
            tile_complete <= 0;
            phase <= VALID_SHAPE ? EXPECT_BLOCK : FAULT;
        end else begin
            case (phase)
                EXPECT_BLOCK: if (block_start_valid) begin
                    if (!coord_valid) begin
                        phase <= FAULT;
                    end else begin
                        saved_plane <= block_plane;
                        saved_x <= block_x;
                        saved_y <= block_y;
                        skip_context <= block_plane == 0 ? 4'd0 : 4'd7 + 4'(above_value.nonzero) + 4'(left_value.nonzero);
                        dc_sign_context <= sign_sum < 0 ? 2'd1 : sign_sum > 0 ? 2'd2 : 2'd0;
                        phase <= CONTEXT;
                    end
                end
                CONTEXT: if (context_ready) phase <= RETIRE;
                RETIRE: if (block_retire_valid) begin
                    if (!retire_nonzero && retire_dc != 0) begin
                        phase <= FAULT;
                    end else begin
                        above[saved_plane][saved_x] <= written_value;
                        left[saved_plane][saved_y[0]] <= written_value;
                        phase <= EXPECT_BLOCK;
                        if (last_block) begin
                            finished[saved_plane] <= 1;
                            if (&(finished | (3'd1 << saved_plane))) begin
                                tile_complete <= 1;
                                phase <= IDLE;
                            end
                        end else if (!saved_x[0]) begin
                            expected_x[saved_plane] <= saved_x + X_BITS'(1);
                        end else if (!saved_y[0]) begin
                            expected_x[saved_plane] <= saved_x - X_BITS'(1);
                            expected_y[saved_plane] <= saved_y + Y_BITS'(1);
                        end else if (saved_x == LAST_X) begin
                            expected_x[saved_plane] <= '0;
                            expected_y[saved_plane] <= saved_y + Y_BITS'(1);
                        end else begin
                            expected_x[saved_plane] <= saved_x + X_BITS'(1);
                            expected_y[saved_plane] <= saved_y - Y_BITS'(1);
                        end
                    end
                end
                default: begin end
            endcase
        end
    end
endmodule
