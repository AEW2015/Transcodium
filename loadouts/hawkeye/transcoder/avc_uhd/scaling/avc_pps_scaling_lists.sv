// Explicit 4:2:0 PPS scaling lists with 8x8 transform enabled.
// Input starts at pic_scaling_list_present_flag[0], MSB first in RBSP order.
module avc_pps_scaling_lists (
    input  logic        clk, rst,
    input  logic        start_valid,
    output logic        start_ready,
    input  logic        bit_valid, bit_data, bit_last,
    output logic        bit_ready,
    output logic        weight_valid,
    input  logic        weight_ready,
    output logic [2:0]  weight_list,
    output logic [5:0]  weight_scan_index, weight_raster_index,
    output logic [7:0]  weight_value,
    output logic        result_valid,
    input  logic        result_ready,
    output logic [2:0]  result_error,
    output logic [11:0] result_bits_read
);
    localparam logic [2:0] TRUNCATED = 1, MISSING_LIST = 2, DEFAULT_LIST = 3, BAD_DELTA = 4;
    localparam logic [3:0] RASTER_4X4 [0:15] = '{
        0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15
    };
    localparam logic [5:0] RASTER_8X8 [0:63] = '{
         0,  1,  8, 16,  9,  2,  3, 10, 17, 24, 32, 25, 18, 11,  4,  5,
        12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13,  6,  7, 14, 21, 28,
        35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
        58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63
    };
    typedef enum logic [2:0] {IDLE, PRESENCE, PREFIX, SUFFIX, EMIT, REPORT} phase_t;
    phase_t phase;
    logic exhausted, repeat_weight, need_bit, long_list;
    logic [3:0] leading_zeros, suffix_left;
    logic [8:0] codeword, next_codeword, code_num;
    logic signed [9:0] delta;
    logic [7:0] last_scale, next_scale;

    assign long_list = weight_list >= 6;
    assign start_ready = !rst && phase == IDLE;
    assign need_bit = phase == PRESENCE || phase == PREFIX || phase == SUFFIX;
    assign bit_ready = !rst && need_bit && !exhausted;
    assign weight_valid = !rst && phase == EMIT;
    assign result_valid = !rst && phase == REPORT;
    assign weight_raster_index = long_list ? RASTER_8X8[weight_scan_index] :
                                            {2'b00, RASTER_4X4[weight_scan_index[3:0]]};
    assign next_codeword = (codeword << 1) | {8'b0, bit_data};
    assign code_num = next_codeword - 1'b1;
    assign delta = code_num[0] ? $signed({2'b00, code_num[8:1]}) + 10'sd1 :
                                 -$signed({2'b00, code_num[8:1]});
    assign next_scale = last_scale + delta[7:0];  // Modulo 256.

    task automatic report(input logic [2:0] error);
        result_error <= error;
        phase <= REPORT;
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            exhausted <= 0;
            repeat_weight <= 0;
            leading_zeros <= 0;
            suffix_left <= 0;
            codeword <= 0;
            last_scale <= 8;
            weight_list <= 0;
            weight_scan_index <= 0;
            weight_value <= 0;
            result_error <= 0;
            result_bits_read <= 0;
        end else if (bit_ready && bit_valid) begin
            exhausted <= bit_last;
            result_bits_read <= result_bits_read + 1'b1;
            case (phase)
                PRESENCE: begin
                    if (bit_data) phase <= PREFIX;
                    else report(MISSING_LIST);
                end
                PREFIX: begin
                    if (bit_data) begin
                        if (leading_zeros == 0) begin
                            weight_value <= last_scale;
                            phase <= EMIT;
                        end else begin
                            suffix_left <= leading_zeros;
                            codeword <= 1;
                            phase <= SUFFIX;
                        end
                    end else if (leading_zeros == 8) begin
                        report(BAD_DELTA);
                    end else begin
                        leading_zeros <= leading_zeros + 1'b1;
                    end
                end
                SUFFIX: begin
                    codeword <= next_codeword;
                    suffix_left <= suffix_left - 1'b1;
                    if (suffix_left == 1) begin
                        if (delta < -128 || delta > 127) begin
                            report(BAD_DELTA);
                        end else if (next_scale == 0 && weight_scan_index == 0) begin
                            report(DEFAULT_LIST);
                        end else begin
                            repeat_weight <= next_scale == 0;
                            weight_value <= next_scale == 0 ? last_scale : next_scale;
                            if (next_scale != 0) last_scale <= next_scale;
                            phase <= EMIT;
                        end
                    end
                end
                default: ;
            endcase
        end else case (phase)
            IDLE: if (start_valid) begin
                exhausted <= 0;
                repeat_weight <= 0;
                leading_zeros <= 0;
                last_scale <= 8;
                weight_list <= 0;
                weight_scan_index <= 0;
                result_error <= 0;
                result_bits_read <= 0;
                phase <= PRESENCE;
            end
            PRESENCE, PREFIX, SUFFIX: if (exhausted) report(TRUNCATED);
            EMIT: if (weight_ready) begin
                leading_zeros <= 0;
                if (weight_scan_index == (long_list ? 6'd63 : 6'd15)) begin
                    if (weight_list == 7) begin
                        report(0);
                    end else begin
                        weight_list <= weight_list + 1'b1;
                        weight_scan_index <= 0;
                        repeat_weight <= 0;
                        last_scale <= 8;
                        phase <= PRESENCE;
                    end
                end else begin
                    weight_scan_index <= weight_scan_index + 1'b1;
                    if (!repeat_weight) phase <= PREFIX;
                end
            end
            REPORT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
