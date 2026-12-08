// Intra16 luma AC from one macroblock, four 4x4 blocks per 8x8 quadrant.
module avc_cabac_i16_luma_ac (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [3:0] coded_pattern,
    input  logic left_available, left_pcm, top_available, top_pcm,
    input  logic [3:0] left_coded, top_coded,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic block_valid,
    input  logic block_ready,
    output logic [3:0] block_index,
    output logic block_coded,
    output logic [14:0] block_significant,
    output logic [255:0] block_levels,
    output logic block_last, block_error
);
    typedef enum logic [2:0] {IDLE, MAP_START, MAP_WAIT, LEVEL_START, LEVEL_WAIT, EMIT} state_t;
    state_t state;
    logic [3:0] pattern, left_edge, top_edge;
    logic saved_left_available, saved_top_available, saved_left_pcm, saved_top_pcm;
    logic [15:0] coded_blocks;
    logic [1:0] x, y;
    logic [3:0] left_idx, top_idx;
    logic map_ready, map_valid, map_error, map_coded;
    logic [15:0] map_significant;
    logic [3:0] map_last;
    logic [4:0] map_nonzero;
    logic map_req_valid, map_rsp_ready, level_req_valid, level_rsp_ready;
    logic [8:0] map_req_context, level_req_context;
    logic [1:0] level_req_mode;
    logic level_ready, level_valid, level_error;
    logic signed [15:0] level_value;
    logic [4:0] magnitude_one, magnitude_greater;
    logic [14:0] pending, after_level;
    logic [3:0] scan_index, raster_index;

    // Low nibble is full scan position 0, which belongs to the DC transform.
    localparam logic [63:0] SCAN_TO_RASTER = 64'hfeb7adc963258410;

    function automatic logic [3:0] block_at(input logic [1:0] col, row);
        return {row[1], col[1], row[0], col[0]};
    endfunction

    assign start_ready = !rst && state == IDLE;
    assign block_valid = !rst && state == EMIT;
    assign block_last = block_index == 4'd15 || block_error;
    assign x = {block_index[2], block_index[0]};
    assign y = {block_index[3], block_index[1]};
    assign left_idx = block_at(x - 2'd1, y);
    assign top_idx = block_at(x, y - 2'd1);
    assign bin_req_valid = !rst && ((state == MAP_WAIT && map_req_valid) || (state == LEVEL_WAIT && level_req_valid));
    assign bin_req_mode = state == LEVEL_WAIT ? level_req_mode : 2'd0;
    assign bin_req_context = state == LEVEL_WAIT ? level_req_context : map_req_context;
    assign bin_rsp_ready = (state == MAP_WAIT && map_rsp_ready) || (state == LEVEL_WAIT && level_rsp_ready);

    always_comb begin
        scan_index = 0;
        for (int i = 0; i < 15; i++)
            if (pending[i]) scan_index = 4'(i);
    end
    assign after_level = pending & ~(15'd1 << scan_index);
    assign raster_index = SCAN_TO_RASTER[4 * (int'(scan_index) + 1) +: 4];

    avc_cabac_i16_ac_map #(.TAG_BITS(1)) significance (
        .clk, .rst, .in_valid(state == MAP_START), .in_ready(map_ready), .in_tag(1'b0),
        .in_coded_known(!pattern[block_index[3:2]]), .in_coded(1'b0),
        .left_available(x != 0 || saved_left_available), .left_pcm(x == 0 && saved_left_pcm),
        .left_block_present(1'b1), .left_block_coded(x != 0 ? coded_blocks[left_idx] : left_edge[y]),
        .top_available(y != 0 || saved_top_available), .top_pcm(y == 0 && saved_top_pcm),
        .top_block_present(1'b1), .top_block_coded(y != 0 ? coded_blocks[top_idx] : top_edge[x]),
        .bin_req_valid(map_req_valid), .bin_req_ready(state == MAP_WAIT && bin_req_ready),
        .bin_req_context(map_req_context), .bin_rsp_valid(state == MAP_WAIT && bin_rsp_valid),
        .bin_rsp_ready(map_rsp_ready), .bin_rsp_value, .bin_rsp_error,
        .out_valid(map_valid), .out_ready(state == MAP_WAIT), .out_tag(), .out_error(map_error),
        .out_coded(map_coded), .out_significant(map_significant), .out_last(map_last), .out_nonzero(map_nonzero)
    );

    avc_cabac_i16_dc_level #(.TAG_BITS(1), .CATEGORY1_AC(1'b1)) coefficient (
        .clk, .rst, .in_valid(state == LEVEL_START), .in_ready(level_ready), .in_tag(1'b0),
        .in_eq1(magnitude_one), .in_gt1(magnitude_greater),
        .bin_req_valid(level_req_valid), .bin_req_ready(state == LEVEL_WAIT && bin_req_ready),
        .bin_req_mode(level_req_mode), .bin_req_context(level_req_context),
        .bin_rsp_valid(state == LEVEL_WAIT && bin_rsp_valid), .bin_rsp_ready(level_rsp_ready),
        .bin_rsp_value, .bin_rsp_error, .out_valid(level_valid), .out_ready(state == LEVEL_WAIT),
        .out_tag(), .out_error(level_error), .out_level(level_value)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (start_valid) begin
                    pattern <= coded_pattern;
                    {saved_left_available, saved_left_pcm, saved_top_available, saved_top_pcm} <=
                        {left_available, left_pcm, top_available, top_pcm};
                    {left_edge, top_edge} <= {left_coded, top_coded};
                    coded_blocks <= 0;
                    block_index <= 0;
                    state <= MAP_START;
                end
                MAP_START: if (map_ready) state <= MAP_WAIT;
                MAP_WAIT: if (map_valid) begin
                    block_coded <= map_coded;
                    coded_blocks[block_index] <= map_coded;
                    block_significant <= map_significant[14:0];
                    block_levels <= 0;
                    pending <= map_significant[14:0];
                    magnitude_one <= 0;
                    magnitude_greater <= 0;
                    block_error <= map_error || map_significant[15] || map_last == 15;
                    state <= map_error || map_significant[15] || map_last == 15 || map_nonzero == 0 ? EMIT : LEVEL_START;
                end
                LEVEL_START: if (level_ready) state <= LEVEL_WAIT;
                LEVEL_WAIT: if (level_valid) begin
                    block_levels[16 * int'(raster_index) +: 16] <= level_value;
                    pending <= after_level;
                    if (level_value == 1 || level_value == -1)
                        magnitude_one <= magnitude_one + 5'd1;
                    else
                        magnitude_greater <= magnitude_greater + 5'd1;
                    block_error <= block_error || level_error;
                    state <= level_error || after_level == 0 ? EMIT : LEVEL_START;
                end
                EMIT: if (block_ready) begin
                    if (block_last) state <= IDLE;
                    else begin
                        block_index <= block_index + 4'd1;
                        state <= MAP_START;
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
