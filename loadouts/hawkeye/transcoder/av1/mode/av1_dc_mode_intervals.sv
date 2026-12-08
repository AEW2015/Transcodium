// Non-coefficient syntax of one 960x1080 tile in the fixed camera AV1 profile.
module av1_dc_mode_intervals (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic tile_enable_update,
    input  logic block_start_valid,
    output logic block_start_ready,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    output logic block_last,
    output logic block_done_valid,
    input  logic block_done_ready,
    output logic out_valid,
    input  logic out_ready,
    output logic [2:0] out_kind,
    output logic [3:0] out_context, out_symbol, out_alphabet,
    output logic [15:0] out_icdf_before, out_icdf_after
);
    localparam logic [15:0] Q15_TOP = 16'd32768;
    typedef enum logic [2:0] {
        SPLIT64, NONE32, SKIP_TXFM, Y_DC, UV_DC, FILTER_INTRA, BLOCK_READY, BLOCK_DONE
    } state_t;
    state_t state;

    logic active, update_enabled;
    logic [4:0] sb_y;
    logic [3:0] sb_x;
    logic [1:0] quadrant, split_context;
    logic [3:0] cdf_row;
    logic [15:0] split_before [0:3];
    logic [15:0] after_endpoint [0:8];
    logic [5:0] update_count [0:8];
    logic [5:0] count;
    logic [2:0] rate;

    assign tile_init_ready = !rst && !active;
    assign block_start_ready = !rst && active && state == BLOCK_READY;
    assign block_done_valid = !rst && active && state == BLOCK_DONE;
    assign block_x = {sb_x, quadrant[0]};
    assign block_y = {sb_y, quadrant[1]};
    assign block_last = sb_y == 5'd16 && sb_x == 4'd14 && quadrant == 2'd3;

    assign split_context = {sb_x != 0, sb_y != 0};
    assign out_valid = !rst && active && state <= FILTER_INTRA;
    assign out_kind = state;
    assign out_symbol = state == SPLIT64 ? 4'd3 : 4'd0;
    always_comb begin
        cdf_row = 4'd0;
        out_context = 4'd0;
        out_alphabet = 4'd2;
        case (state)
            SPLIT64: begin
                cdf_row = 4'(split_context);
                out_context = 4'd12 + cdf_row;
                out_alphabet = 4'd10;
            end
            NONE32: begin
                cdf_row = 4'd4;
                out_context = 4'd8;
                out_alphabet = 4'd10;
            end
            SKIP_TXFM: cdf_row = 4'd5;
            Y_DC: begin
                cdf_row = 4'd6;
                out_alphabet = 4'd13;
            end
            UV_DC: begin
                cdf_row = 4'd7;
                out_context = 4'd1; // CfL is allowed at 32x32 even though DC is selected.
                out_alphabet = 4'd14;
            end
            FILTER_INTRA: cdf_row = 4'd8;
            default: begin end
        endcase
    end
    // Every row always emits the same symbol. CDF adaptation is independent
    // at each endpoint, so only the two endpoints used by SPLIT and the one
    // endpoint below symbol 0 for all other rows need to be retained.
    assign out_icdf_before = state == SPLIT64 ? split_before[split_context] : Q15_TOP;
    assign out_icdf_after = after_endpoint[cdf_row];
    assign count = update_count[cdf_row];
    assign rate = 3'd4 + {1'b0, count[5:4]} + {2'b0, out_alphabet > 3};

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 1'b0;
            state <= BLOCK_READY;
            sb_y <= '0;
            sb_x <= '0;
            quadrant <= '0;
        end else if (tile_init_valid && tile_init_ready) begin
            state <= BLOCK_READY;
            active <= 1'b1;
            update_enabled <= tile_enable_update;
            sb_y <= '0;
            sb_x <= '0;
            quadrant <= '0;
            update_count <= '{default: '0};
            // Inverse Q15 defaults from libaom 3.8.2 av1_init_mode_probs.
            split_before <= '{16'd9690, 16'd23271, 16'd24420, 16'd31281};
            after_endpoint <= '{
                16'd3202, 16'd4824, 16'd4085, 16'd1570, 16'd14306,
                16'd1097, 16'd17180, 16'd22361, 16'd10425
            };
        end else if (block_start_valid && block_start_ready) begin
            state <= quadrant == 0 ? SPLIT64 : NONE32;
        end else if (out_valid && out_ready) begin
            if (update_enabled) begin
                update_count[cdf_row] <= count + {5'b0, count < 32};
                after_endpoint[cdf_row] <= out_icdf_after - (out_icdf_after >> rate);
                if (state == SPLIT64)
                    split_before[split_context] <= out_icdf_before +
                        ((Q15_TOP - out_icdf_before) >> rate);
            end
            case (state)
                SPLIT64: state <= NONE32;
                NONE32: state <= SKIP_TXFM;
                SKIP_TXFM: state <= Y_DC;
                Y_DC: state <= UV_DC;
                UV_DC: state <= FILTER_INTRA;
                FILTER_INTRA: state <= BLOCK_DONE;
                default: state <= BLOCK_READY;
            endcase
        end else if (block_done_valid && block_done_ready) begin
            state <= BLOCK_READY;
            if (block_last) begin
                active <= 1'b0;
            end else begin
                quadrant <= quadrant + 2'd1;
                if (quadrant == 3) begin
                    if (sb_x == 14) begin
                        sb_x <= '0;
                        sb_y <= sb_y + 5'd1;
                    end else begin
                        sb_x <= sb_x + 4'd1;
                    end
                end
            end
        end
    end
endmodule
