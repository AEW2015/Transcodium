// Progressive Intra16 luma DC block, inverse-scanned into the Hadamard input.
module avc_cabac_i16_luma_dc (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic left_available, left_pcm, left_i16, left_dc_coded,
    input  logic top_available, top_pcm, top_i16, top_dc_coded,
    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,
    output logic block_valid,
    input  logic block_ready,
    output logic block_coded,
    output logic [15:0] block_significant,
    output logic [255:0] block_levels,
    output logic block_error
);
    typedef enum logic [2:0] {IDLE, MAP_WAIT, LEVEL_START, LEVEL_WAIT, EMIT} phase_t;
    localparam logic [63:0] SCAN_TO_RASTER = 64'hfeb7adc963258410;
    phase_t phase;
    logic map_ready, map_valid, map_error, map_coded;
    logic map_req, map_rsp_ready, level_req, level_rsp_ready;
    logic [8:0] map_context, level_context;
    logic [1:0] level_mode;
    logic [15:0] map_significant, pending, after_level;
    logic [3:0] scan_index;
    logic [4:0] equal_one, greater_one;
    logic level_ready, level_valid, level_error;
    logic signed [15:0] level_value;

    assign start_ready = !rst && phase == IDLE && map_ready;
    assign block_valid = !rst && phase == EMIT;
    assign bin_req_valid = !rst && ((phase == MAP_WAIT && map_req) || (phase == LEVEL_WAIT && level_req));
    assign bin_req_context = phase == LEVEL_WAIT ? level_context : map_context;
    assign bin_req_mode = phase == LEVEL_WAIT ? level_mode : 2'd0;
    assign bin_rsp_ready = (phase == MAP_WAIT && map_rsp_ready) || (phase == LEVEL_WAIT && level_rsp_ready);
    assign after_level = pending & ~(16'd1 << scan_index);

    always_comb begin
        scan_index = 0;
        for (int i = 0; i < 16; i++)
            if (pending[i]) scan_index = 4'(i);
    end

    avc_cabac_i16_dc_map #(.TAG_BITS(1)) significance (
        .clk, .rst, .in_valid(start_valid && phase == IDLE), .in_ready(map_ready), .in_tag(1'b0),
        .in_coded_known(1'b0), .in_coded(1'b0),
        .left_available, .left_pcm, .left_i16, .left_dc_coded,
        .top_available, .top_pcm, .top_i16, .top_dc_coded,
        .bin_req_valid(map_req), .bin_req_ready(phase == MAP_WAIT && bin_req_ready), .bin_req_context(map_context),
        .bin_rsp_valid(phase == MAP_WAIT && bin_rsp_valid), .bin_rsp_ready(map_rsp_ready), .bin_rsp_value, .bin_rsp_error,
        .out_valid(map_valid), .out_ready(phase == MAP_WAIT), .out_tag(), .out_error(map_error),
        .out_coded(map_coded), .out_significant(map_significant), .out_last(), .out_nonzero()
    );
    avc_cabac_i16_dc_level #(.TAG_BITS(1)) coefficient (
        .clk, .rst, .in_valid(phase == LEVEL_START), .in_ready(level_ready), .in_tag(1'b0),
        .in_eq1(equal_one), .in_gt1(greater_one),
        .bin_req_valid(level_req), .bin_req_ready(phase == LEVEL_WAIT && bin_req_ready),
        .bin_req_mode(level_mode), .bin_req_context(level_context),
        .bin_rsp_valid(phase == LEVEL_WAIT && bin_rsp_valid), .bin_rsp_ready(level_rsp_ready),
        .bin_rsp_value, .bin_rsp_error, .out_valid(level_valid), .out_ready(phase == LEVEL_WAIT),
        .out_tag(), .out_error(level_error), .out_level(level_value)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
        end else begin
            case (phase)
                IDLE: if (start_valid && start_ready) phase <= MAP_WAIT;
                MAP_WAIT: if (map_valid) begin
                    {block_coded, block_significant, block_error} <= {map_coded, map_significant, map_error};
                    block_levels <= 0;
                    pending <= map_significant;
                    equal_one <= 0;
                    greater_one <= 0;
                    phase <= map_error || !map_coded ? EMIT : LEVEL_START;
                end
                LEVEL_START: if (level_ready) phase <= LEVEL_WAIT;
                LEVEL_WAIT: if (level_valid) begin
                    block_levels[16 * int'(SCAN_TO_RASTER[4*int'(scan_index)+:4]) +: 16] <= level_value;
                    pending <= after_level;
                    if (level_value == 1 || level_value == -1)
                        equal_one <= equal_one + 5'd1;
                    else
                        greater_one <= greater_one + 5'd1;
                    block_error <= level_error;
                    phase <= level_error || after_level == 0 ? EMIT : LEVEL_START;
                end
                EMIT: if (block_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
