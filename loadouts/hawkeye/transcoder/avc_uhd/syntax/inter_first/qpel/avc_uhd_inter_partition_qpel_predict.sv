// Unweighted 8-bit 4:2:0 prediction for a single L0 reference and either one
// 16x16 partition or two 8x16 partitions. Output order is Y, Cb and Cr raster.
module avc_uhd_inter_partition_qpel_predict #(
    parameter int LUMA_WIDTH = 3840,
    parameter int LUMA_HEIGHT = 2160,
    parameter int REFERENCE_BITS = 16
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [REFERENCE_BITS-1:0] reference_handle,
    input  logic [11:0] origin_x, origin_y,
    input  logic split_8x16,
    input  logic signed [15:0] mv_x_qpel, mv_y_qpel, right_mv_x_qpel, right_mv_y_qpel,

    output logic fetch_valid,
    input  logic fetch_ready,
    output logic [REFERENCE_BITS-1:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    input  logic fetch_response_valid,
    output logic fetch_response_ready,
    input  logic [7:0] fetch_response_pixel,
    input  logic fetch_response_error,

    output logic out_valid,
    input  logic out_ready,
    output logic [1:0] out_plane,
    output logic [3:0] out_x, out_y,
    output logic [7:0] out_pixel,
    output logic out_last, out_error
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE, OUTPUT} phase_t;
    typedef logic signed [17:0] coord_t;
    typedef logic signed [23:0] sum_t;
    phase_t phase;

    logic [11:0] saved_x, saved_y, max_x, max_y;
    logic signed [15:0] left_mv_x, left_mv_y, right_mv_x, right_mv_y, motion_x, motion_y;
    logic saved_split, luma, right, blend_needed, second_sample, integer_chroma;
    logic [2:0] x_fraction, y_fraction, tap_x, tap_y, last_x_tap, last_y_tap;
    logic [3:0] half_position, last_coordinate, x_weight, y_weight;
    logic filter_x, filter_y, unsupported_start;
    logic signed [6:0] luma_x_weight, luma_y_weight;
    logic signed [13:0] filter_weight;
    coord_t source_x, source_y;
    sum_t sum, next_sum, rounded;
    logic [7:0] first_sample, sample_pixel;
    logic [7:0] averaged;

    function automatic logic signed [6:0] six_tap(input logic [2:0] tap);
        case (tap)
            1, 4: return -7'sd5;
            2, 3: return 7'sd20;
            default: return 7'sd1;
        endcase
    endfunction

    function automatic logic [3:0] luma_half_position(input logic [1:0] fx, fy, input logic second);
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

    function automatic logic [11:0] clamp_coordinate(input coord_t coordinate, input logic [11:0] maximum);
        if (coordinate < 0) return 0;
        if (coordinate > coord_t'({1'b0, maximum})) return maximum;
        return coordinate[11:0];
    endfunction

    function automatic logic [7:0] clip_pixel(input sum_t value);
        if (value < 0) return 0;
        if (value > 255) return 255;
        return value[7:0];
    endfunction

    assign start_ready = !reset && phase == IDLE;
    assign fetch_valid = !reset && phase == REQUEST;
    assign fetch_response_ready = !reset && phase == RESPONSE;
    assign out_valid = !reset && phase == OUTPUT;
    assign out_last = out_error || (out_plane == 2 && out_x == 7 && out_y == 7);
    assign fetch_plane = out_plane;

    assign luma = out_plane == 0;
    assign right = saved_split && (luma ? out_x[3] : out_x[2]);
    assign motion_x = right ? right_mv_x : left_mv_x;
    assign motion_y = right ? right_mv_y : left_mv_y;
    assign x_fraction = motion_x[2:0];
    assign y_fraction = motion_y[2:0];
    assign blend_needed = luma && (x_fraction[0] || y_fraction[0]);
    assign half_position = luma_half_position(x_fraction[1:0], y_fraction[1:0], second_sample);
    assign filter_x = half_position[2];
    assign filter_y = half_position[0];
    assign integer_chroma = x_fraction == 0 && y_fraction == 0;
    assign last_x_tap = luma ? (filter_x ? 3'd5 : 3'd0) : (integer_chroma ? 3'd0 : 3'd1);
    assign last_y_tap = luma ? (filter_y ? 3'd5 : 3'd0) : (integer_chroma ? 3'd0 : 3'd1);
    assign last_coordinate = luma ? 4'd15 : 4'd7;
    assign x_weight = tap_x == 0 ? 4'd8 - {1'b0, x_fraction} : {1'b0, x_fraction};
    assign y_weight = tap_y == 0 ? 4'd8 - {1'b0, y_fraction} : {1'b0, y_fraction};
    assign luma_x_weight = filter_x ? six_tap(tap_x) : 7'sd1;
    assign luma_y_weight = filter_y ? six_tap(tap_y) : 7'sd1;
    assign filter_weight = luma ? luma_x_weight * luma_y_weight :
                           integer_chroma ? 14'sd1 : $signed({1'b0, x_weight}) * $signed({1'b0, y_weight});
    assign next_sum = sum + sum_t'(filter_weight) * sum_t'({1'b0, fetch_response_pixel});
    assign rounded = luma ? (filter_x && filter_y ? (next_sum + 24'sd512) >>> 10 :
                             filter_x || filter_y ? (next_sum + 24'sd16) >>> 5 : next_sum) :
                     integer_chroma ? next_sum : (next_sum + 24'sd32) >>> 6;
    assign sample_pixel = clip_pixel(rounded);
    assign averaged = 8'(({1'b0, first_sample} + {1'b0, sample_pixel} + 9'd1) >> 1);

    assign max_x = luma ? 12'(LUMA_WIDTH - 1) : 12'(LUMA_WIDTH / 2 - 1);
    assign max_y = luma ? 12'(LUMA_HEIGHT - 1) : 12'(LUMA_HEIGHT / 2 - 1);
    assign fetch_x = clamp_coordinate(source_x, max_x);
    assign fetch_y = clamp_coordinate(source_y, max_y);
    assign unsupported_start = origin_x > 12'(LUMA_WIDTH - 16) || origin_y > 12'(LUMA_HEIGHT - 16) ||
                               origin_x[3:0] != 0 || origin_y[3:0] != 0;

    always_comb begin
        if (luma) begin
            source_x = coord_t'({1'b0, saved_x}) + coord_t'({1'b0, out_x}) + (coord_t'(motion_x) >>> 2) +
                       coord_t'({1'b0, half_position[3]}) + coord_t'({1'b0, tap_x}) - (filter_x ? 18'sd2 : 18'sd0);
            source_y = coord_t'({1'b0, saved_y}) + coord_t'({1'b0, out_y}) + (coord_t'(motion_y) >>> 2) +
                       coord_t'({1'b0, half_position[1]}) + coord_t'({1'b0, tap_y}) - (filter_y ? 18'sd2 : 18'sd0);
        end else begin
            source_x = coord_t'({1'b0, saved_x[11:1]}) + coord_t'({1'b0, out_x}) +
                       (coord_t'(motion_x) >>> 3) + coord_t'({1'b0, tap_x});
            source_y = coord_t'({1'b0, saved_y[11:1]}) + coord_t'({1'b0, out_y}) +
                       (coord_t'(motion_y) >>> 3) + coord_t'({1'b0, tap_y});
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (start_valid) begin
                {saved_x, saved_y, saved_split} <= {origin_x, origin_y, split_8x16};
                {left_mv_x, left_mv_y, right_mv_x, right_mv_y} <= {mv_x_qpel, mv_y_qpel, right_mv_x_qpel, right_mv_y_qpel};
                fetch_handle <= reference_handle;
                {out_plane, out_x, out_y, out_pixel, sum, tap_x, tap_y, second_sample} <= '0;
                out_error <= unsupported_start;
                phase <= unsupported_start ? OUTPUT : REQUEST;
            end
            REQUEST: if (fetch_ready) phase <= RESPONSE;
            RESPONSE: if (fetch_response_valid) begin
                if (fetch_response_error) begin
                    out_pixel <= 0;
                    out_error <= 1;
                    phase <= OUTPUT;
                end else if (tap_x == last_x_tap && tap_y == last_y_tap) begin
                    if (blend_needed && !second_sample) begin
                        first_sample <= sample_pixel;
                        second_sample <= 1;
                        {tap_x, tap_y, sum} <= '0;
                        phase <= REQUEST;
                    end else begin
                        out_pixel <= blend_needed ? averaged : sample_pixel;
                        phase <= OUTPUT;
                    end
                end else begin
                    sum <= next_sum;
                    if (tap_x == last_x_tap) begin
                        tap_x <= 0;
                        tap_y <= tap_y + 1'b1;
                    end else tap_x <= tap_x + 1'b1;
                    phase <= REQUEST;
                end
            end
            OUTPUT: if (out_ready) begin
                if (out_last) phase <= IDLE;
                else begin
                    if (out_x == last_coordinate) begin
                        out_x <= 0;
                        if (out_y == last_coordinate) begin
                            out_plane <= out_plane + 1'b1;
                            out_y <= 0;
                        end else out_y <= out_y + 1'b1;
                    end else out_x <= out_x + 1'b1;
                    {sum, tap_x, tap_y, second_sample} <= '0;
                    phase <= REQUEST;
                end
            end
            default: phase <= IDLE;
        endcase
    end
endmodule
