// H.264 8-bit Intra_16x16 luma and 4:2:0 chroma DC transform and scaling.
// Input levels and output indices use raster order. Chroma uses four levels.
module avc_uhd_dc_transform (
    input  logic                clk, reset,
    input  logic                in_valid,
    output logic                in_ready,
    input  logic                chroma,
    input  logic [5:0]          qp,
    input  logic [7:0]          weight,
    input  logic [255:0]        levels,
    output logic                out_valid,
    input  logic                out_ready,
    output logic [3:0]          out_index,
    output logic signed [15:0]  out_dc,
    output logic                out_last, out_error
);
    localparam logic [29:0] NORM_DC = {5'd18, 5'd16, 5'd14, 5'd13, 5'd11, 5'd10};
    typedef logic signed [19:0] level_t;
    typedef logic signed [35:0] wide_t;
    typedef logic [79:0] line_t;
    typedef enum logic [1:0] {IDLE, TRANSFORM, EMIT} phase_t;
    phase_t phase;
    logic saved_chroma, bad_parameters;
    logic [3:0] index;
    logic signed [4:0] saved_shift;
    logic signed [13:0] factor;
    logic [63:0] saved_chroma_levels;
    line_t rows[4], columns[4];
    level_t transformed[16], decoded_chroma[4], current;
    level_t chroma_top0, chroma_top1, chroma_bottom0, chroma_bottom1;
    wide_t product, value;

    function automatic line_t hadamard(input level_t a, b, c, d);
        level_t sum0, diff0, sum1, diff1;
        sum0 = a + b;
        diff0 = a - b;
        sum1 = c + d;
        diff1 = c - d;
        return {diff0 + diff1, diff0 - diff1, sum0 - sum1, sum0 + sum1};
    endfunction

    function automatic level_t lane(input logic [255:0] data, input int pos);
        return level_t'($signed(data[pos*16+:16]));
    endfunction

    function automatic logic outside_dc(input wide_t data);
        return data < -36'sd32768 || data > 36'sd32767;
    endfunction

    for (genvar col = 0; col < 4; col++) begin : join_columns
        assign columns[col] = hadamard(level_t'(rows[0][col*20+:20]), level_t'(rows[1][col*20+:20]),
                                      level_t'(rows[2][col*20+:20]), level_t'(rows[3][col*20+:20]));
    end

    assign chroma_top0 = level_t'($signed(saved_chroma_levels[15:0])) + level_t'($signed(saved_chroma_levels[31:16]));
    assign chroma_top1 = level_t'($signed(saved_chroma_levels[15:0])) - level_t'($signed(saved_chroma_levels[31:16]));
    assign chroma_bottom0 = level_t'($signed(saved_chroma_levels[47:32])) + level_t'($signed(saved_chroma_levels[63:48]));
    assign chroma_bottom1 = level_t'($signed(saved_chroma_levels[47:32])) - level_t'($signed(saved_chroma_levels[63:48]));
    assign decoded_chroma[0] = chroma_top0 + chroma_bottom0;
    assign decoded_chroma[1] = chroma_top1 + chroma_bottom1;
    assign decoded_chroma[2] = chroma_top0 - chroma_bottom0;
    assign decoded_chroma[3] = chroma_top1 - chroma_bottom1;

    assign in_ready = phase == IDLE && !reset;
    assign current = transformed[index];
    assign product = wide_t'(current) * factor;

    always_comb begin
        if (saved_shift >= 0)
            value = product <<< saved_shift;
        else if (saved_chroma)
            value = product >>> -saved_shift;
        else
            value = (product + (36'sd1 <<< (-saved_shift - 1))) >>> -saved_shift;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            out_valid <= 0;
        end else begin
            if (out_valid && out_ready)
                out_valid <= 0;

            case (phase)
                IDLE: if (in_valid) begin
                    saved_chroma <= chroma;
                    bad_parameters <= qp > 51 || weight == 0;
                    saved_shift <= 5'(qp / 6'd6) - (chroma ? 5'sd5 : 5'sd6);
                    factor <= 14'(weight) * 14'(NORM_DC[5 * int'(qp % 6'd6)+:5]);
                    saved_chroma_levels <= levels[63:0];
                    for (int row = 0; row < 4; row++)
                        rows[row] <= hadamard(lane(levels, row*4), lane(levels, row*4+1),
                                              lane(levels, row*4+2), lane(levels, row*4+3));
                    index <= 0;
                    phase <= TRANSFORM;
                end
                TRANSFORM: begin
                    for (int pos = 0; pos < 16; pos++)
                        transformed[pos] <= saved_chroma ? decoded_chroma[pos % 4] :
                                            level_t'(columns[pos % 4][(pos / 4)*20+:20]);
                    phase <= EMIT;
                end
                EMIT: if (!out_valid || out_ready) begin
                    out_valid <= 1;
                    out_index <= index;
                    out_last <= saved_chroma ? index == 3 : index == 15;
                    out_error <= bad_parameters || outside_dc(wide_t'(current)) || outside_dc(value);
                    out_dc <= bad_parameters || outside_dc(wide_t'(current)) || outside_dc(value) ? 16'sd0 : value[15:0];
                    index <= index + 1'b1;
                    if (saved_chroma ? index == 3 : index == 15)
                        phase <= IDLE;
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
