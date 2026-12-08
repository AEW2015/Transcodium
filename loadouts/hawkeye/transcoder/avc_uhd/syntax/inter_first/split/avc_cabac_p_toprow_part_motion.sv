// Top-row P motion for a single L0 reference. The 8x16 split serially decodes
// both MVDs on the caller's CABAC stream. The right partition's A neighbor is
// the decoded left partition, while B and C are unavailable on this row.
module avc_cabac_p_toprow_part_motion (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic split_8x16,
    input  logic left_available,
    input  logic [7:0] left_abs_mvd_x, left_abs_mvd_y,
    input  logic signed [15:0] left_mv_x, left_mv_y,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic out_valid,
    input  logic out_ready,
    output logic out_error, out_split_8x16,
    output logic signed [15:0] first_mvd_x, first_mvd_y, first_mv_x, first_mv_y,
    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y
);
    typedef enum logic [1:0] {IDLE, WORKER_START, WORKER_RUN, OUTPUT} phase_t;
    phase_t phase;
    logic right_partition, worker_ready, worker_valid, worker_error;
    logic [7:0] a_abs_mvd_x, a_abs_mvd_y;
    logic signed [15:0] a_mv_x, a_mv_y, decoded_mvd_x, decoded_mvd_y;

    function automatic logic [7:0] magnitude(input logic signed [15:0] difference);
        logic [15:0] absolute;
        absolute = difference[15] ? 16'(-difference) : 16'(difference);
        return absolute > 70 ? 8'd70 : absolute[7:0];
    endfunction

    assign in_ready = !rst && phase == IDLE;
    assign out_valid = !rst && phase == OUTPUT;

    avc_cabac_mvd worker (
        .clk, .rst, .in_valid(phase == WORKER_START), .in_ready(worker_ready),
        .neighbor_x_sum(a_abs_mvd_x), .neighbor_y_sum(a_abs_mvd_y),
        .bin_req_valid, .bin_req_ready, .bin_req_mode, .bin_req_context,
        .bin_rsp_valid, .bin_rsp_ready, .bin_rsp_value, .bin_rsp_error,
        .out_valid(worker_valid), .out_ready(phase == WORKER_RUN), .out_error(worker_error),
        .mvd_x(decoded_mvd_x), .mvd_y(decoded_mvd_y)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (in_valid) begin
                right_partition <= 0;
                out_split_8x16 <= split_8x16;
                {a_mv_x, a_mv_y} <= left_available ? {left_mv_x, left_mv_y} : '0;
                {a_abs_mvd_x, a_abs_mvd_y} <= left_available ? {left_abs_mvd_x, left_abs_mvd_y} : '0;
                {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <= '0;
                phase <= WORKER_START;
            end
            WORKER_START: if (worker_ready) phase <= WORKER_RUN;
            WORKER_RUN: if (worker_valid) begin
                if (right_partition) begin
                    {second_mvd_x, second_mvd_y} <= {decoded_mvd_x, decoded_mvd_y};
                    second_mv_x <= a_mv_x + decoded_mvd_x;
                    second_mv_y <= a_mv_y + decoded_mvd_y;
                    out_error <= worker_error;
                    phase <= OUTPUT;
                end else begin
                    {first_mvd_x, first_mvd_y} <= {decoded_mvd_x, decoded_mvd_y};
                    first_mv_x <= a_mv_x + decoded_mvd_x;
                    first_mv_y <= a_mv_y + decoded_mvd_y;
                    if (out_split_8x16 && !worker_error) begin
                        a_mv_x <= a_mv_x + decoded_mvd_x;
                        a_mv_y <= a_mv_y + decoded_mvd_y;
                        {a_abs_mvd_x, a_abs_mvd_y} <= {magnitude(decoded_mvd_x), magnitude(decoded_mvd_y)};
                        right_partition <= 1;
                        phase <= WORKER_START;
                    end else begin
                        out_error <= worker_error;
                        phase <= OUTPUT;
                    end
                end
            end
            OUTPUT: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
