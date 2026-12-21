// Unweighted uni-directional 16x16 H.264 predictor for integer and
// diagonal half-sample luma. Chroma uses the full 4:2:0 bilinear phases.
module avc_uhd_inter_first_predict #(
    parameter int LUMA_WIDTH = 3840,
    parameter int LUMA_HEIGHT = 2160,
    parameter int REFERENCE_BITS = 16
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [REFERENCE_BITS-1:0] reference_handle,
    input  logic [11:0] origin_x, origin_y,
    input  logic signed [15:0] mv_x_qpel, mv_y_qpel,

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

    logic [11:0] saved_x, saved_y;
    logic signed [15:0] saved_mv_x, saved_mv_y;
    logic diagonal, integer_sample;
    logic [2:0] x_fraction, y_fraction, tap_x, tap_y, last_tap;
    logic [3:0] last_coordinate, x_weight, y_weight;
    logic [11:0] max_x, max_y;
    coord_t source_x, source_y;
    logic signed [13:0] filter_weight;
    sum_t sum, next_sum, weighted_value;

    function automatic logic signed [6:0] six_tap(input logic [2:0] tap);
        case (tap)
            1, 4: return -7'sd5;
            2, 3: return 7'sd20;
            default: return 7'sd1;
        endcase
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

    assign x_fraction = saved_mv_x[2:0];
    assign y_fraction = saved_mv_y[2:0];
    assign integer_sample = out_plane == 0 ? !diagonal : (x_fraction == 0 && y_fraction == 0);
    assign last_tap = integer_sample ? 3'd0 : out_plane == 0 ? 3'd5 : 3'd1;
    assign last_coordinate = out_plane == 0 ? 4'd15 : 4'd7;
    assign x_weight = tap_x == 0 ? 4'd8 - {1'b0, x_fraction} : {1'b0, x_fraction};
    assign y_weight = tap_y == 0 ? 4'd8 - {1'b0, y_fraction} : {1'b0, y_fraction};
    assign filter_weight = integer_sample ? 14'sd1 :
                           out_plane == 0 ? six_tap(tap_x) * six_tap(tap_y) :
                           $signed({1'b0, x_weight}) * $signed({1'b0, y_weight});
    assign weighted_value = sum_t'(filter_weight) * sum_t'({1'b0, fetch_response_pixel});
    assign next_sum = sum + weighted_value;

    assign max_x = out_plane == 0 ? 12'(LUMA_WIDTH - 1) : 12'(LUMA_WIDTH / 2 - 1);
    assign max_y = out_plane == 0 ? 12'(LUMA_HEIGHT - 1) : 12'(LUMA_HEIGHT / 2 - 1);
    assign fetch_x = clamp_coordinate(source_x, max_x);
    assign fetch_y = clamp_coordinate(source_y, max_y);

    always_comb begin
        if (out_plane == 0) begin
            source_x = coord_t'({1'b0, saved_x}) + coord_t'({1'b0, out_x}) +
                       (coord_t'(saved_mv_x) >>> 2) + coord_t'({1'b0, tap_x}) - (diagonal ? 18'sd2 : 18'sd0);
            source_y = coord_t'({1'b0, saved_y}) + coord_t'({1'b0, out_y}) +
                       (coord_t'(saved_mv_y) >>> 2) + coord_t'({1'b0, tap_y}) - (diagonal ? 18'sd2 : 18'sd0);
        end else begin
            source_x = coord_t'({1'b0, saved_x[11:1]}) + coord_t'({1'b0, out_x}) +
                       (coord_t'(saved_mv_x) >>> 3) + coord_t'({1'b0, tap_x});
            source_y = coord_t'({1'b0, saved_y[11:1]}) + coord_t'({1'b0, out_y}) +
                       (coord_t'(saved_mv_y) >>> 3) + coord_t'({1'b0, tap_y});
        end
    end

    logic unsupported_start;
    assign unsupported_start = origin_x > 12'(LUMA_WIDTH - 16) || origin_y > 12'(LUMA_HEIGHT - 16) ||
                               origin_x[3:0] != 0 || origin_y[3:0] != 0 ||
                               ({mv_x_qpel[1:0], mv_y_qpel[1:0]} != 0 &&
                                {mv_x_qpel[1:0], mv_y_qpel[1:0]} != 4'b1010);

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (start_valid) begin
                saved_x <= origin_x;
                saved_y <= origin_y;
                saved_mv_x <= mv_x_qpel;
                saved_mv_y <= mv_y_qpel;
                diagonal <= mv_x_qpel[1];
                fetch_handle <= reference_handle;
                out_plane <= 0;
                out_x <= 0;
                out_y <= 0;
                out_pixel <= 0;
                out_error <= unsupported_start;
                sum <= 0;
                tap_x <= 0;
                tap_y <= 0;
                phase <= unsupported_start ? OUTPUT : REQUEST;
            end
            REQUEST: if (fetch_ready) phase <= RESPONSE;
            RESPONSE: if (fetch_response_valid) begin
                if (fetch_response_error) begin
                    out_pixel <= 0;
                    out_error <= 1;
                    phase <= OUTPUT;
                end else if (tap_x == last_tap && tap_y == last_tap) begin
                    if (integer_sample) out_pixel <= fetch_response_pixel;
                    else if (out_plane == 0) out_pixel <= clip_pixel((next_sum + 24'sd512) >>> 10);
                    else out_pixel <= clip_pixel((next_sum + 24'sd32) >>> 6);
                    phase <= OUTPUT;
                end else begin
                    sum <= next_sum;
                    if (tap_x == last_tap) begin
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
                    sum <= 0;
                    tap_x <= 0;
                    tap_y <= 0;
                    phase <= REQUEST;
                end
            end
            default: phase <= IDLE;
        endcase
    end
endmodule
