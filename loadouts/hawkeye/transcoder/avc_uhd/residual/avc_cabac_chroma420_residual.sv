// Progressive 4:2:0 intra residual in bitstream order, both DC blocks then Cb and Cr AC.
module avc_cabac_chroma420_residual (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [1:0] coded_pattern,
    input  logic left_available, left_pcm, top_available, top_pcm,
    input  logic [1:0] left_dc_coded, top_dc_coded,
    input  logic [3:0] left_ac_coded, top_ac_coded,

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
    typedef enum logic [2:0] {IDLE, BLOCK_START, MAP_REQUEST, MAP_RESPONSE, LEVEL_START, LEVEL_WAIT, EMIT} state_t;
    typedef enum logic [1:0] {CBF, SIGNIFICANT, LAST} map_kind_t;
    localparam logic [63:0] SCAN_TO_RASTER = 64'hfeb7adc963258410;
    state_t state;
    map_kind_t map_kind;
    logic [1:0] pattern, left_dc_edge, top_dc_edge;
    logic [3:0] left_ac_edge, top_ac_edge;
    logic saved_left_available, saved_left_pcm, saved_top_available, saved_top_pcm;
    logic [7:0] coded_ac;
    logic is_dc, use_block, left_condition, top_condition;
    logic [2:0] ac_index;
    logic [1:0] cbf_increment;
    logic [3:0] position, terminal, last_scan, raster_index;
    logic [14:0] pending, after_level, inferred_mask;
    logic [8:0] map_context, level_context;
    logic [4:0] equal_one, greater_one;
    logic level_ready, level_valid, level_error, level_req, level_rsp_ready;
    logic [1:0] level_mode;
    logic signed [15:0] level_value;

    assign start_ready = !rst && state == IDLE;
    assign block_valid = !rst && state == EMIT;
    assign block_last = block_error || block_index == 4'd9;
    assign is_dc = block_index < 4'd2;
    assign use_block = is_dc ? pattern != 0 : pattern == 2;
    assign ac_index = 3'(block_index - 4'd2);
    assign terminal = is_dc ? 4'd3 : 4'd14;
    assign cbf_increment = {top_condition, left_condition};
    assign inferred_mask = block_significant | (15'd1 << terminal);
    assign after_level = pending & ~(15'd1 << last_scan);
    assign raster_index = is_dc ? last_scan : SCAN_TO_RASTER[4 * (int'(last_scan) + 1) +: 4];

    always_comb begin
        if (is_dc) begin
            left_condition = !saved_left_available || saved_left_pcm || left_dc_edge[block_index[0]];
            top_condition = !saved_top_available || saved_top_pcm || top_dc_edge[block_index[0]];
        end else begin
            left_condition = ac_index[0] ? coded_ac[ac_index - 3'd1] :
                             !saved_left_available || saved_left_pcm || left_ac_edge[{ac_index[2], ac_index[1]}];
            top_condition = ac_index[1] ? coded_ac[ac_index - 3'd2] :
                            !saved_top_available || saved_top_pcm || top_ac_edge[{ac_index[2], ac_index[0]}];
        end
    end

    always_comb begin
        case (map_kind)
            CBF: map_context = (is_dc ? 9'd97 : 9'd101) + 9'(cbf_increment);
            SIGNIFICANT: map_context = (is_dc ? 9'd149 : 9'd152) + 9'(position);
            LAST: map_context = (is_dc ? 9'd210 : 9'd213) + 9'(position);
            default: map_context = 0;
        endcase
        last_scan = 0;
        for (int i = 0; i < 15; i++)
            if (pending[i]) last_scan = 4'(i);
    end

    assign bin_req_valid = !rst && (state == MAP_REQUEST || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = state != LEVEL_WAIT ? map_context :
                             level_mode == 0 ? level_context + (is_dc ? 9'd30 : 9'd39) : 9'd0;
    assign bin_rsp_ready = !rst && (state == MAP_RESPONSE || (state == LEVEL_WAIT && level_rsp_ready));

    // Chroma shares the progressive level binarization. The caller-facing
    // context bases are 257 and 266, translated from the shared engine's 227.
    avc_cabac_i16_dc_level #(.TAG_BITS(1)) coefficient (
        .clk, .rst, .in_valid(state == LEVEL_START), .in_ready(level_ready), .in_tag(1'b0),
        .in_eq1(equal_one), .in_gt1(greater_one),
        .bin_req_valid(level_req), .bin_req_ready(state == LEVEL_WAIT && bin_req_ready),
        .bin_req_mode(level_mode), .bin_req_context(level_context),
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
                    {left_dc_edge, top_dc_edge, left_ac_edge, top_ac_edge} <=
                        {left_dc_coded, top_dc_coded, left_ac_coded, top_ac_coded};
                    coded_ac <= 0;
                    block_index <= 0;
                    state <= BLOCK_START;
                end
                BLOCK_START: begin
                    block_coded <= 0;
                    block_significant <= 0;
                    block_levels <= 0;
                    equal_one <= 0;
                    greater_one <= 0;
                    position <= 0;
                    block_error <= pattern == 3;
                    map_kind <= CBF;
                    state <= pattern != 3 && use_block ? MAP_REQUEST : EMIT;
                end
                MAP_REQUEST: if (bin_req_ready) state <= MAP_RESPONSE;
                MAP_RESPONSE: if (bin_rsp_valid) begin
                    if (bin_rsp_error) begin
                        block_error <= 1;
                        state <= EMIT;
                    end else if (map_kind == CBF) begin
                        block_coded <= bin_rsp_value;
                        if (!is_dc) coded_ac[ac_index] <= bin_rsp_value;
                        map_kind <= SIGNIFICANT;
                        state <= bin_rsp_value ? MAP_REQUEST : EMIT;
                    end else if (map_kind == SIGNIFICANT && bin_rsp_value) begin
                        block_significant[position] <= 1;
                        map_kind <= LAST;
                        state <= MAP_REQUEST;
                    end else if (map_kind == LAST && bin_rsp_value) begin
                        pending <= block_significant;
                        state <= LEVEL_START;
                    end else if (position == terminal - 4'd1) begin
                        block_significant <= inferred_mask;
                        pending <= inferred_mask;
                        state <= LEVEL_START;
                    end else begin
                        position <= position + 4'd1;
                        map_kind <= SIGNIFICANT;
                        state <= MAP_REQUEST;
                    end
                end
                LEVEL_START: if (level_ready) state <= LEVEL_WAIT;
                LEVEL_WAIT: if (level_valid) begin
                    block_levels[16 * int'(raster_index) +: 16] <= level_value;
                    pending <= after_level;
                    if (level_value == 1 || level_value == -1)
                        equal_one <= equal_one + 5'd1;
                    else
                        greater_one <= greater_one + 5'd1;
                    block_error <= level_error;
                    state <= level_error || after_level == 0 ? EMIT : LEVEL_START;
                end
                EMIT: if (block_ready) begin
                    if (block_last) state <= IDLE;
                    else begin
                        block_index <= block_index + 4'd1;
                        state <= BLOCK_START;
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
