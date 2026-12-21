// First-row B motion with one L1 reference. Retain the previous macroblock’s
// two right-edge motion records and decode each coded partition in scan order.
module avc_cabac_b_l1_grid_motion (
    input  logic clk, rst, new_slice, commit_macroblock, commit_direct,
    input  logic in_valid,
    output logic in_ready,
    input  logic split_8x16, split_16x8, split_8x8, left_available,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic signed [15:0] left_top_mv_x, left_top_mv_y,
    output logic out_valid,
    input  logic out_ready,
    output logic out_error, out_split_8x16, out_split_16x8, out_split_8x8,
    output logic signed [15:0] first_mvd_x, first_mvd_y, first_mv_x, first_mv_y,
    output logic signed [15:0] third_mvd_x, third_mvd_y, third_mv_x, third_mv_y,
    output logic signed [15:0] fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y,
    output logic signed [15:0] second_mvd_x, second_mvd_y, second_mv_x, second_mv_y
);
    typedef enum logic [1:0] {IDLE, WORKER_START, WORKER_RUN, OUTPUT} phase_t;
    phase_t phase;
    logic worker_ready, worker_valid, worker_error, have_left;
    logic [1:0] active_partition;
    logic [7:0] neighbor_abs_x, neighbor_abs_y;
    logic [7:0] edge_abs_x[2], edge_abs_y[2];
    logic signed [15:0] edge_mv_x[2], edge_mv_y[2];
    logic signed [15:0] predictor_x, predictor_y, decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y;

    function automatic logic [7:0] magnitude(input logic signed [15:0] difference);
        logic [15:0] absolute;
        absolute = difference[15] ? 16'(-difference) : 16'(difference);
        return absolute > 70 ? 8'd70 : absolute[7:0];
    endfunction

    function automatic logic signed [15:0] median(input logic signed [15:0] a, b, c);
        if ((a <= b && b <= c) || (c <= b && b <= a)) return b;
        if ((b <= a && a <= c) || (c <= a && a <= b)) return a;
        return c;
    endfunction

    assign in_ready = !rst && phase == IDLE;
    assign out_valid = !rst && phase == OUTPUT;
    assign {left_top_mv_x, left_top_mv_y} = {edge_mv_x[0], edge_mv_y[0]};
    assign decoded_mv_x = predictor_x + decoded_mvd_x;
    assign decoded_mv_y = predictor_y + decoded_mvd_y;

    avc_cabac_mvd worker (
        .clk, .rst(rst || new_slice), .in_valid(phase == WORKER_START), .in_ready(worker_ready),
        .neighbor_x_sum(neighbor_abs_x), .neighbor_y_sum(neighbor_abs_y),
        .bin_req_valid, .bin_req_ready, .bin_req_mode, .bin_req_context,
        .bin_rsp_valid, .bin_rsp_ready, .bin_rsp_value, .bin_rsp_error,
        .out_valid(worker_valid), .out_ready(phase == WORKER_RUN), .out_error(worker_error),
        .mvd_x(decoded_mvd_x), .mvd_y(decoded_mvd_y)
    );

    always_ff @(posedge clk) begin
        if (rst || new_slice) begin
            phase <= IDLE;
            for (int row = 0; row < 2; row++) begin
                {edge_abs_x[row], edge_abs_y[row], edge_mv_x[row], edge_mv_y[row]} <= '0;
            end
        end else begin
            if (commit_macroblock) begin
                for (int row = 0; row < 2; row++) begin
                    // Spatial Direct inherits A at the top-left of the macroblock.
                    // It uses no MVD syntax and publishes that same motion on both edges.
                    if (commit_direct) begin
                        {edge_abs_x[row], edge_abs_y[row]} <= '0;
                        {edge_mv_x[row], edge_mv_y[row]} <= {edge_mv_x[0], edge_mv_y[0]};
                    end else if (out_split_8x8 && row == 1) begin
                        {edge_abs_x[row], edge_abs_y[row]} <= {magnitude(fourth_mvd_x), magnitude(fourth_mvd_y)};
                        {edge_mv_x[row], edge_mv_y[row]} <= {fourth_mv_x, fourth_mv_y};
                    end else if (out_split_8x8 || out_split_8x16 || (out_split_16x8 && row == 1)) begin
                        {edge_abs_x[row], edge_abs_y[row]} <= {magnitude(second_mvd_x), magnitude(second_mvd_y)};
                        {edge_mv_x[row], edge_mv_y[row]} <= {second_mv_x, second_mv_y};
                    end else begin
                        {edge_abs_x[row], edge_abs_y[row]} <= {magnitude(first_mvd_x), magnitude(first_mvd_y)};
                        {edge_mv_x[row], edge_mv_y[row]} <= {first_mv_x, first_mv_y};
                    end
                end
            end
            case (phase)
                IDLE: if (in_valid) begin
                    active_partition <= 0;
                    have_left <= left_available;
                    {out_split_8x16, out_split_16x8, out_split_8x8} <= {split_8x16, split_16x8, split_8x8};
                    {predictor_x, predictor_y} <= left_available ? {edge_mv_x[0], edge_mv_y[0]} : '0;
                    {neighbor_abs_x, neighbor_abs_y} <= left_available ? {edge_abs_x[0], edge_abs_y[0]} : '0;
                    {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <= '0;
                    {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} <= '0;
                    {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} <= '0;
                    phase <= WORKER_START;
                end
                WORKER_START: if (worker_ready) phase <= WORKER_RUN;
                WORKER_RUN: if (worker_valid) begin
                    if (active_partition == 3) begin
                        {fourth_mvd_x, fourth_mvd_y, fourth_mv_x, fourth_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        out_error <= worker_error;
                        phase <= OUTPUT;
                    end else if (active_partition == 2) begin
                        {third_mvd_x, third_mvd_y, third_mv_x, third_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        if (worker_error) begin
                            out_error <= 1;
                            phase <= OUTPUT;
                        end else begin
                            // A=third, B=second, and D=first replace unavailable C.
                            predictor_x <= median(decoded_mv_x, second_mv_x, first_mv_x);
                            predictor_y <= median(decoded_mv_y, second_mv_y, first_mv_y);
                            neighbor_abs_x <= magnitude(decoded_mvd_x) + magnitude(second_mvd_x);
                            neighbor_abs_y <= magnitude(decoded_mvd_y) + magnitude(second_mvd_y);
                            active_partition <= 3;
                            phase <= WORKER_START;
                        end
                    end else if (active_partition == 1) begin
                        {second_mvd_x, second_mvd_y, second_mv_x, second_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        if (out_split_8x8 && !worker_error) begin
                            // A=lower left edge, B=first, C=second.
                            predictor_x <= median(have_left ? edge_mv_x[1] : 16'sd0, first_mv_x, decoded_mv_x);
                            predictor_y <= median(have_left ? edge_mv_y[1] : 16'sd0, first_mv_y, decoded_mv_y);
                            neighbor_abs_x <= (have_left ? edge_abs_x[1] : 8'd0) + magnitude(first_mvd_x);
                            neighbor_abs_y <= (have_left ? edge_abs_y[1] : 8'd0) + magnitude(first_mvd_y);
                            active_partition <= 2;
                            phase <= WORKER_START;
                        end else begin
                            out_error <= worker_error;
                            phase <= OUTPUT;
                        end
                    end else begin
                        {first_mvd_x, first_mvd_y, first_mv_x, first_mv_y} <=
                            {decoded_mvd_x, decoded_mvd_y, decoded_mv_x, decoded_mv_y};
                        if ((out_split_8x16 || out_split_16x8 || out_split_8x8) && !worker_error) begin
                            if (out_split_16x8 && have_left) begin
                                {predictor_x, predictor_y} <= {edge_mv_x[1], edge_mv_y[1]};
                                neighbor_abs_x <= edge_abs_x[1] + magnitude(decoded_mvd_x);
                                neighbor_abs_y <= edge_abs_y[1] + magnitude(decoded_mvd_y);
                            end else begin
                                {predictor_x, predictor_y} <= {decoded_mv_x, decoded_mv_y};
                                {neighbor_abs_x, neighbor_abs_y} <= {magnitude(decoded_mvd_x), magnitude(decoded_mvd_y)};
                            end
                            active_partition <= 1;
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
    end
endmodule
