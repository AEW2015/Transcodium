// Four adjacent unweighted luma predictions from one edge-clamped reference window.
// window[0][0] is two rows above and two columns left of the first integer sample.
module avc_uhd_qpel_luma4 (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [1:0] fraction_x, fraction_y,
    input  logic [5:0][8:0][7:0] window,
    output logic out_valid,
    input  logic out_ready,
    output logic [3:0][7:0] pixels
);
    typedef logic signed [23:0] sum_t;
    typedef logic signed [14:0] tap_sum_t;

    logic stage_valid, advance_output;
    logic [1:0] saved_fx, saved_fy;
    tap_sum_t horizontal [6][4];
    tap_sum_t vertical [5];
    logic [7:0] integer_pixels [2][5];

    function automatic sum_t filter6(input sum_t a, b, c, d, e, f);
        sum_t negative_pair, positive_pair;
        negative_pair = b + e;
        positive_pair = c + d;
        return a + f - (negative_pair <<< 2) - negative_pair +
               (positive_pair <<< 4) + (positive_pair <<< 2);
    endfunction

    function automatic sum_t extend_pixel(input logic [7:0] pixel);
        return sum_t'({1'b0, pixel});
    endfunction

    function automatic logic [7:0] clip_pixel(input sum_t value);
        if (value < 0) return 0;
        if (value > 255) return 255;
        return value[7:0];
    endfunction

    function automatic logic [3:0] half_position(input logic [1:0] fx, fy, input logic second);
        logic [1:0] hx, hy;
        if (fx[0] && fy[0]) begin
            hx = second ? {fx[1], 1'b0} : 2'd1;
            hy = second ? 2'd1 : {fy[1], 1'b0};
        end else begin
            hx = {1'b0, fx[1]} + 2'(second && fx[0]);
            hy = {1'b0, fy[1]} + 2'(second && fy[0]);
        end
        return {hx, hy};
    endfunction

    function automatic logic [7:0] half_sample(input logic [1:0] lane, input logic [3:0] position,
                                               input logic [7:0] diagonal);
        logic [2:0] integer_column, horizontal_row;
        integer_column = {1'b0, lane} + {2'b0, position[3]};
        horizontal_row = 3'd2 + {2'b0, position[1]};
        case ({position[2], position[0]})
            2'b11: return diagonal;
            2'b10: return clip_pixel((sum_t'(horizontal[horizontal_row][lane]) + 24'sd16) >>> 5);
            2'b01: return clip_pixel((sum_t'(vertical[integer_column]) + 24'sd16) >>> 5);
            default: return integer_pixels[position[1]][integer_column];
        endcase
    endfunction

    function automatic logic [7:0] interpolate(input logic [1:0] lane, input logic [1:0] fx, fy);
        sum_t diagonal_raw;
        logic [7:0] diagonal, first, second;
        diagonal_raw = filter6(sum_t'(horizontal[0][lane]), sum_t'(horizontal[1][lane]),
                              sum_t'(horizontal[2][lane]), sum_t'(horizontal[3][lane]),
                              sum_t'(horizontal[4][lane]), sum_t'(horizontal[5][lane]));
        diagonal = clip_pixel((diagonal_raw + 24'sd512) >>> 10);
        first = half_sample(lane, half_position(fx, fy, 1'b0), diagonal);
        second = half_sample(lane, half_position(fx, fy, 1'b1), diagonal);
        return (fx[0] || fy[0]) ? 8'(({1'b0, first} + {1'b0, second} + 9'd1) >> 1) : first;
    endfunction

    assign advance_output = !out_valid || out_ready;
    assign in_ready = !reset && (!stage_valid || advance_output);

    always_ff @(posedge clk) begin
        if (reset) begin
            stage_valid <= 0;
            out_valid <= 0;
        end else begin
            if (in_ready) begin
                stage_valid <= in_valid;
                if (in_valid) begin
                    saved_fx <= fraction_x;
                    saved_fy <= fraction_y;
                    for (int row = 0; row < 6; ++row)
                        for (int lane = 0; lane < 4; ++lane)
                            horizontal[row][lane] <= tap_sum_t'(filter6(
                                extend_pixel(window[row][lane]), extend_pixel(window[row][lane + 1]),
                                extend_pixel(window[row][lane + 2]), extend_pixel(window[row][lane + 3]),
                                extend_pixel(window[row][lane + 4]), extend_pixel(window[row][lane + 5])));
                    for (int column = 0; column < 5; ++column) begin
                        vertical[column] <= tap_sum_t'(filter6(
                            extend_pixel(window[0][column + 2]), extend_pixel(window[1][column + 2]),
                            extend_pixel(window[2][column + 2]), extend_pixel(window[3][column + 2]),
                            extend_pixel(window[4][column + 2]), extend_pixel(window[5][column + 2])));
                        integer_pixels[0][column] <= window[2][column + 2];
                        integer_pixels[1][column] <= window[3][column + 2];
                    end
                end
            end
            if (advance_output) begin
                out_valid <= stage_valid;
                if (stage_valid)
                    for (int lane = 0; lane < 4; ++lane)
                        pixels[lane] <= interpolate(2'(lane), saved_fx, saved_fy);
            end
        end
    end
endmodule
