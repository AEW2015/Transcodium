`timescale 1ns/1ps
// Sparse-input Main 8-bit inverse DCT. Each valid output contains LANES
// consecutive signed residuals, ordered from the least significant halfword.
module hevc_inverse_transform_lanes #(
    parameter int SIZE = 32,
    parameter int LANES = SIZE/2,
    parameter bit DC_REPEAT = 0,
    localparam int AXIS = $clog2(SIZE)
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic coeff_valid,
    output logic coeff_ready,
    input logic [AXIS-1:0] coeff_x, coeff_y,
    input logic signed [15:0] coeff,
    input logic finish_valid,
    output logic finish_ready,
    output logic residual_valid,
    input logic residual_ready,
    output logic [LANES*16-1:0] residual,
    output logic residual_last
);
    localparam int GROUPS = SIZE/(2*LANES);
    localparam int GROUP_BITS = GROUPS > 1 ? $clog2(GROUPS) : 1;
    localparam int OUTPUT_GROUPS = SIZE/LANES;
    localparam int OUTPUT_BITS = $clog2(OUTPUT_GROUPS);
    localparam logic signed [7:0] PHASE [0:32] = '{
        90,90,90,90,89,88,87,85,83,82,80,78,75,73,70,67,64,
        61,57,54,50,46,43,38,36,31,25,22,18,13,9,4,0
    };
    typedef logic [SIZE*SIZE/2-1:0][7:0] transform_t;

    function automatic transform_t build_matrix();
        transform_t values;
        int phase;
        bit negative;
        for (int k = 0; k < SIZE; k++)
            for (int n = 0; n < SIZE/2; n++) begin
                phase = ((32/SIZE)*k*(2*n+1)) % 128;
                if (phase > 64) phase = 128-phase;
                negative = phase > 32;
                if (negative) phase = 64-phase;
                values[k*(SIZE/2)+n] = k == 0 ? 8'd64 : negative ? -PHASE[phase] : PHASE[phase];
            end
        return values;
    endfunction
    localparam transform_t MATRIX = build_matrix();

    // An N-point dot product of signed 16-bit samples and 8-bit
    // coefficients fits within 28 signed bits for N <= 32.
    function automatic logic signed [15:0] round_residual(
        input logic signed [27:0] value, input logic intermediate_pass
    );
        logic signed [28:0] extended, rounded;
        extended = {value[27],value};
        rounded = intermediate_pass ? (extended + 29'sd64) >>> 7 :
                                      (extended + 29'sd2048) >>> 12;
        return rounded > 32767 ? 16'sh7fff : rounded < -32768 ? 16'sh8000 : rounded[15:0];
    endfunction

    typedef enum logic [2:0] {IDLE, LOAD, ISSUE, DRAIN, COMMIT, DRAIN_OUTPUT, SEND_DC} state_t;
    state_t state;
    logic first_pass;
    logic [AXIS:0] x_limit, y_limit;
    logic [AXIS-1:0] vector_index, frequency;
    logic [GROUP_BITS-1:0] group_index;
    logic [OUTPUT_BITS-1:0] output_group;
    logic output_active, output_final_row;
    logic signed [15:0] dc_coeff, dc_residual;
    wire issue_first = state == ISSUE && first_pass;
    wire issue_second = state == ISSUE && !first_pass;
    wire take_coeff = coeff_valid && coeff_ready;
    wire [2*AXIS-1:0] in_address = {coeff_y,coeff_x};
    wire [2*AXIS-1:0] first_address = {frequency,vector_index};
    wire [AXIS:0] next_frequency = {1'b0,frequency} + 1'b1;
    wire last_frequency = next_frequency == (first_pass ? y_limit : x_limit);
    wire last_group = group_index == GROUP_BITS'(GROUPS-1);
    wire last_first_vector = {1'b0,vector_index} + 1'b1 == x_limit;
    wire taking_dc = take_coeff && coeff_x == 0 && coeff_y == 0;
    wire dc_only = x_limit == 1 && y_limit == 1 && (!take_coeff || taking_dc);
    wire signed [15:0] final_dc = taking_dc ? coeff : dc_coeff;
    wire signed [16:0] rounded_dc = $signed({final_dc[15],final_dc}) + 17'sd65;
    wire sending_dc = DC_REPEAT && state == SEND_DC;

    (* ram_style = "block" *) logic signed [15:0] inputs [0:SIZE*SIZE-1];
    logic [SIZE*SIZE-1:0] present;
    logic signed [15:0] input_sample;
    logic sample_present;
    logic read_valid, read_last, read_odd;
    logic product_valid, product_last, product_odd;
    logic signed [15:0] bank_sample [0:SIZE-1];
    wire signed [15:0] source_sample = first_pass ?
        (sample_present ? input_sample : 16'sd0) : bank_sample[vector_index];
    wire [AXIS-2:0] group_base = (AXIS-1)'(group_index)*LANES;
    (* use_dsp = "no" *) logic signed [27:0] even_sum [0:LANES-1];
    (* use_dsp = "no" *) logic signed [27:0] odd_sum [0:LANES-1];
    logic signed [15:0] low_result [0:LANES-1], high_result [0:LANES-1];
    logic signed [15:0] row_results [0:SIZE-1];

    assign start_ready = !reset && state == IDLE;
    assign coeff_ready = !reset && state == LOAD;
    assign finish_ready = coeff_ready;
    assign residual_valid = !reset && output_active;
    assign residual_last = residual_valid && (sending_dc ? (&vector_index) : output_final_row) &&
                           (&output_group);
    wire advance_output = residual_valid && residual_ready;
    // A completed row can be consumed while the next row is computed.
    // The single row buffer must be empty before a result can overwrite it.
    wire commit_now = state == COMMIT && (first_pass || !output_active);

    always_ff @(posedge clk) begin
        if (take_coeff) inputs[in_address] <= coeff;
        if (issue_first) begin
            input_sample <= inputs[first_address];
            sample_present <= present[first_address];
        end
    end

    // Mirror symmetry makes T[k,N-1-n] equal to T[k,n] for even k
    // and -T[k,n] for odd k. Both spatial outputs share one product.
    for (genvar lane = 0; lane < LANES; lane++) begin : mac_lane
        logic signed [7:0] weight;
        (* use_dsp = "yes" *) logic signed [23:0] product;
        wire [AXIS-2:0] coordinate = group_base + (AXIS-1)'(lane);
        always_ff @(posedge clk) begin
            if (state == ISSUE) weight <= $signed(MATRIX[{frequency,coordinate}]);
            if (read_valid) product <= source_sample * weight;
            if (reset || commit_now) begin
                even_sum[lane] <= 0;
                odd_sum[lane] <= 0;
            end else if (product_valid) begin
                if (product_odd) odd_sum[lane] <= odd_sum[lane] + 28'(product);
                else even_sum[lane] <= even_sum[lane] + 28'(product);
            end
        end
        assign low_result[lane] = round_residual(even_sum[lane]+odd_sum[lane],first_pass);
        assign high_result[lane] = round_residual(even_sum[lane]-odd_sum[lane],first_pass);
        assign residual[16*lane +: 16] = sending_dc ? dc_residual :
            row_results[{output_group,$clog2(LANES)'(lane)}];
    end

    // A bank per spatial row allows mirrored first-pass writes in parallel
    // and reads one coefficient from the selected row on each second-pass issue.
    for (genvar row = 0; row < SIZE; row++) begin : transpose_bank
        localparam int MIRROR = row < SIZE/2 ? row : SIZE-1-row;
        localparam int BANK_GROUP = MIRROR/LANES;
        localparam int BANK_LANE = MIRROR%LANES;
        (* ram_style = "distributed" *) logic signed [15:0] transpose [0:SIZE-1];
        wire signed [15:0] result = row < SIZE/2 ? low_result[BANK_LANE] : high_result[BANK_LANE];
        always_ff @(posedge clk) begin
            if (issue_second && vector_index == AXIS'(row)) bank_sample[row] <= transpose[frequency];
            if (commit_now && group_index == GROUP_BITS'(BANK_GROUP)) begin
                if (first_pass) transpose[vector_index] <= result;
                else row_results[row] <= result;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            read_valid <= 0;
            product_valid <= 0;
            output_active <= 0;
        end else begin
            read_valid <= state == ISSUE;
            read_last <= last_frequency;
            read_odd <= frequency[0];
            product_valid <= read_valid;
            product_last <= read_last;
            product_odd <= read_odd;
            if (advance_output) begin
                output_group <= output_group + 1'b1;
                if ((&output_group) && (!sending_dc || residual_last)) output_active <= 0;
            end
            case (state)
                IDLE: if (start_valid) begin
                    present <= '0;
                    x_limit <= 1;
                    y_limit <= 1;
                    dc_coeff <= 0;
                    state <= LOAD;
                end
                LOAD: begin
                    if (DC_REPEAT && taking_dc) dc_coeff <= coeff;
                    if (take_coeff) begin
                        present[in_address] <= 1;
                        if ({1'b0,coeff_x} >= x_limit) x_limit <= {1'b0,coeff_x} + 1'b1;
                        if ({1'b0,coeff_y} >= y_limit) y_limit <= {1'b0,coeff_y} + 1'b1;
                    end
                    if (finish_valid && DC_REPEAT && dc_only) begin
                        // Applying the two DC-only rounding stages gives
                        // floor((coefficient + 65) / 128) for all int16 inputs.
                        dc_residual <= 16'(rounded_dc >>> 7);
                        vector_index <= 0;
                        output_group <= 0;
                        output_active <= 1;
                        state <= SEND_DC;
                    end else if (finish_valid) begin
                        first_pass <= 1;
                        vector_index <= 0;
                        frequency <= 0;
                        group_index <= 0;
                        state <= ISSUE;
                    end
                end
                ISSUE: if (last_frequency) state <= DRAIN;
                       else frequency <= frequency + 1'b1;
                DRAIN: if (product_valid && product_last) state <= COMMIT;
                COMMIT: if (commit_now) begin
                    frequency <= 0;
                    if (!last_group) begin
                        group_index <= group_index + 1'b1;
                        state <= ISSUE;
                    end else begin
                        group_index <= 0;
                        if (first_pass) begin
                            first_pass <= !last_first_vector;
                            vector_index <= last_first_vector ? '0 : vector_index + 1'b1;
                            state <= ISSUE;
                        end else begin
                            output_group <= 0;
                            output_active <= 1;
                            output_final_row <= &vector_index;
                            vector_index <= vector_index + 1'b1;
                            state <= (&vector_index) ? DRAIN_OUTPUT : ISSUE;
                        end
                    end
                end
                DRAIN_OUTPUT: if (advance_output && residual_last) state <= IDLE;
                SEND_DC: if (advance_output && (&output_group)) begin
                    vector_index <= vector_index + 1'b1;
                    if (residual_last) state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end

    if ((SIZE != 8 && SIZE != 16 && SIZE != 32) ||
        LANES < 2 || LANES > SIZE/2 || (LANES & (LANES-1)) != 0)
        initial $fatal(1, "Inverse DCT requires SIZE=8/16/32 and a power-of-two LANES in [2,SIZE/2]");
endmodule
