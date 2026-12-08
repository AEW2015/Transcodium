// Progressive H.264 category-5 luma residual, four 8x8 blocks per macroblock.
module avc_cabac_luma8_residual (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [3:0] coded_pattern,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic block_valid,
    input  logic block_ready,
    output logic [1:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last, block_error
);
    typedef enum logic [2:0] {IDLE, BLOCK_START, MAP_REQUEST, MAP_RESPONSE, LEVEL_START, LEVEL_WAIT, EMIT} state_t;
    // H.264 progressive 8x8 residual context offsets and inverse scan.
    localparam logic [255:0] SIGNIFICANT_CTX =
        256'h0caebdcb9ae96bdcb689ae9876bdcb67789a9877763344445544433445543210;
    localparam logic [255:0] LAST_CTX =
        256'h0888777766665555444444443333333322222222222222221111111111111110;
    localparam logic [383:0] SCAN =
        384'hffedefdbdf35ba77e6b74efacec95e5cf59d92bcb9e31aa371538718d51b8a9c2885a4cc1442d2660611283089408040;

    state_t state;
    logic [3:0] pattern;
    logic read_last;
    logic [5:0] position, highest, raster;
    logic [63:0] pending, pending_after_level;
    logic [8:0] map_context, level_context;
    logic [2:0] equal_one, greater_one;
    logic level_ready, level_valid, level_error, level_req, level_rsp_ready;
    logic [1:0] level_mode;
    logic signed [15:0] level_value;

    assign start_ready = !rst && state == IDLE;
    assign block_valid = !rst && state == EMIT;
    assign block_last = block_error || block_index == 3;
    assign pending_after_level = pending & ~(64'd1 << highest);
    assign raster = SCAN[6*int'(highest)+:6];
    assign map_context = read_last ? 9'd417 + 9'(LAST_CTX[4*int'(position)+:4]) :
                                     9'd402 + 9'(SIGNIFICANT_CTX[4*int'(position)+:4]);
    assign bin_req_valid = !rst && (state == MAP_REQUEST || (state == LEVEL_WAIT && level_req));
    assign bin_req_mode = state == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_req_context = state != LEVEL_WAIT ? map_context : level_mode == 0 ? level_context + 9'd199 : 9'd0;
    assign bin_rsp_ready = !rst && (state == MAP_RESPONSE || (state == LEVEL_WAIT && level_rsp_ready));

    always_comb begin
        highest = 0;
        for (int i = 0; i < 64; i++)
            if (pending[i]) highest = 6'(i);
    end

    // The shared level machine implements the same binarization at context base 227.
    // Only the saturated precursor counts 3 and 4 are visible to its contexts.
    avc_cabac_i16_dc_level #(.TAG_BITS(1)) coefficient (
        .clk, .rst, .in_valid(state == LEVEL_START), .in_ready(level_ready), .in_tag(1'b0),
        .in_eq1({2'b0, equal_one}), .in_gt1({2'b0, greater_one}),
        .bin_req_valid(level_req), .bin_req_ready(state == LEVEL_WAIT && bin_req_ready),
        .bin_req_mode(level_mode), .bin_req_context(level_context), .bin_rsp_valid(state == LEVEL_WAIT && bin_rsp_valid),
        .bin_rsp_ready(level_rsp_ready), .bin_rsp_value, .bin_rsp_error, .out_valid(level_valid),
        .out_ready(state == LEVEL_WAIT), .out_tag(), .out_error(level_error), .out_level(level_value)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (start_valid) begin
                    pattern <= coded_pattern;
                    block_index <= 0;
                    state <= BLOCK_START;
                end
                BLOCK_START: begin
                    block_coded <= pattern[block_index];
                    block_error <= 0;
                    block_significant <= 0;
                    block_levels <= 0;
                    position <= 0;
                    read_last <= 0;
                    equal_one <= 0;
                    greater_one <= 0;
                    // Progressive 4:2:0 category 5 uses the luma CBP flag directly.
                    state <= pattern[block_index] ? MAP_REQUEST : EMIT;
                end
                MAP_REQUEST: if (bin_req_ready) state <= MAP_RESPONSE;
                MAP_RESPONSE: if (bin_rsp_valid) begin
                    if (bin_rsp_error) begin
                        block_error <= 1;
                        state <= EMIT;
                    end else if (!read_last && bin_rsp_value) begin
                        block_significant[position] <= 1;
                        read_last <= 1;
                        state <= MAP_REQUEST;
                    end else if (read_last && bin_rsp_value) begin
                        pending <= block_significant;
                        state <= LEVEL_START;
                    end else if (position == 62) begin
                        block_significant[63] <= 1;
                        pending <= {1'b1, block_significant[62:0]};
                        state <= LEVEL_START;
                    end else begin
                        position <= position + 6'd1;
                        read_last <= 0;
                        state <= MAP_REQUEST;
                    end
                end
                LEVEL_START: if (level_ready) state <= LEVEL_WAIT;
                LEVEL_WAIT: if (level_valid) begin
                    block_levels[16*int'(raster)+:16] <= level_value;
                    pending <= pending_after_level;
                    if (level_value == 1 || level_value == -1) begin
                        if (equal_one < 3) equal_one <= equal_one + 3'd1;
                    end else if (greater_one < 4) begin
                        greater_one <= greater_one + 3'd1;
                    end
                    block_error <= level_error;
                    state <= level_error || pending_after_level == 0 ? EMIT : LEVEL_START;
                end
                EMIT: if (block_ready) begin
                    if (block_last) state <= IDLE;
                    else begin
                        block_index <= block_index + 2'd1;
                        state <= BLOCK_START;
                    end
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
