package hevc_luma_coefficients;
    // Each row is packed with tap zero in the low byte.
    function automatic logic signed [7:0] coefficient(input logic [1:0] frac,
                                                       input integer tap);
        logic [63:0] weights;
        case (frac)
            0: weights = 64'h0000000040000000;
            1: weights = 64'h0001fb113af604ff;
            2: weights = 64'hff04f52828f504ff;
            3: weights = 64'hff04f63a11fb0100;
        endcase
        if (tap < 0 || tap > 7) return 0;
        return $signed(weights[tap*8 +: 8]);
    endfunction
endpackage

// Horizontal HEVC luma dot products. The caller extends picture edges and
// applies HEVC's stage-specific shifts, rounding and clipping.
module hevc_luma_pair #(
    parameter bit NATIVE = 0
) (
    input  logic        clk,
    input  logic        reset,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic [1:0]  phase,
    input  logic [71:0] pixels, // p0 in the low byte
    output logic        out_valid,
    input  logic        out_ready,
    output logic signed [31:0] sum_a,
    output logic signed [31:0] sum_b,
    output logic        issue,
    output logic        loading
);
    import hevc_luma_coefficients::coefficient;

    logic signed [31:0] dot_a, dot_b;
    logic [3:0] pipe_valid;
    logic [2:0] read_pos, write_pos;
    logic [3:0] queued, outstanding;
    logic [63:0] output_fifo [8];
    logic backend_ready, retire;

    assign in_ready = !reset && backend_ready && outstanding < 8;
    assign issue = in_valid && in_ready;
    assign out_valid = !reset && queued != 0;
    assign retire = out_valid && out_ready;
    assign {sum_b, sum_a} = output_fifo[read_pos];

    // The DSP pipeline has no downstream ready input. Reserve one FIFO
    // entry per accepted request, including those still in the pipeline.
    always_ff @(posedge clk) begin
        if (reset) begin
            pipe_valid <= 0;
            read_pos <= 0;
            write_pos <= 0;
            outstanding <= 0;
            queued <= 0;
        end else begin
            pipe_valid <= {pipe_valid[2:0], issue};
            if (retire) read_pos <= read_pos + 1'b1;
            if (pipe_valid[3]) begin
                output_fifo[write_pos] <= {dot_b, dot_a};
                write_pos <= write_pos + 1'b1;
            end
            outstanding <= outstanding + {3'b0, issue} - {3'b0, retire};
            queued <= queued + {3'b0, pipe_valid[3]} - {3'b0, retire};
        end
    end

    if (NATIVE) begin : native_filter
        typedef enum logic [1:0] {IDLE, DRAIN, LOAD, SETTLE} load_state;
        load_state state;
        logic [1:0] loaded_phase, requested_phase;
        logic phase_valid;
        logic [3:0] step;
        logic [79:0] centered;
        logic [7:0] side_a, side_b;
        logic signed [31:0] centered_a, centered_b;

        assign backend_ready = state == IDLE && phase_valid && phase == loaded_phase;
        assign loading = state != IDLE;
        assign dot_a = centered_a + 32'sd8192;
        assign dot_b = centered_b + 32'sd8192;
        assign centered[79:72] = 0;
        for (genvar lane = 0; lane < 9; ++lane) begin : recenter
            assign centered[lane*8 +: 8] = pixels[lane*8 +: 8] ^ 8'h80;
        end

        // Match the existing Agilex 5 side-feed schedule. Supply the
        // exponent placeholders first, then lanes (4,9) down to (0,5),
        // alternating the second and first weight columns.
        always_ff @(posedge clk) begin
            if (reset) begin
                side_a <= 0;
                side_b <= 0;
            end else if (state == LOAD && step >= 2 && step <= 11) begin
                side_a <= coefficient(requested_phase, 4 - ((int'(step) - 2) / 2)
                                       - int'(!step[0]));
                side_b <= coefficient(requested_phase, 9 - ((int'(step) - 2) / 2)
                                       - int'(!step[0]));
            end else begin
                side_a <= 0;
                side_b <= 0;
            end
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                state <= IDLE;
                phase_valid <= 0;
                requested_phase <= 0;
                loaded_phase <= 0;
                step <= 0;
            end else case (state)
                IDLE: if (in_valid && !backend_ready) begin
                    requested_phase <= phase;
                    state <= DRAIN;
                end
                DRAIN: if (pipe_valid == 0) begin
                    step <= 0;
                    state <= LOAD;
                end
                LOAD: if (step == 12) begin
                    step <= 0;
                    state <= SETTLE;
                end else step <= step + 1'b1;
                SETTLE: if (step == 9) begin
                    phase_valid <= 1;
                    loaded_phase <= requested_phase;
                    state <= IDLE;
                end else step <= step + 1'b1;
            endcase
        end

        tensor_gate_tensor dsp (
            .clk(clk), .clr0(reset), .clr1(reset), .ena(1'b1),
            .load_bb_one(state == LOAD && step < 12), .load_bb_two(1'b0),
            .load_buf_sel(1'b0), .side_in_1(side_a), .side_in_2(side_b),
            .data_in_1(centered[7:0]), .data_in_2(centered[15:8]),
            .data_in_3(centered[23:16]), .data_in_4(centered[31:24]),
            .data_in_5(centered[39:32]), .data_in_6(centered[47:40]),
            .data_in_7(centered[55:48]), .data_in_8(centered[63:56]),
            .data_in_9(centered[71:64]), .data_in_10(centered[79:72]),
            .fxp32_col_1(centered_a), .fxp32_col_2(centered_b)
        );
    end else begin : scalar_filter
        logic signed [31:0] first [4], second [4];
        logic signed [31:0] accum_a, accum_b;
        assign backend_ready = 1;
        assign loading = 0;
        assign dot_a = first[3];
        assign dot_b = second[3];
        always_comb begin
            accum_a = 0;
            accum_b = 0;
            for (int tap = 0; tap < 8; ++tap) begin
                accum_a += $signed({1'b0, pixels[tap*8 +: 8]}) * coefficient(phase, tap);
                accum_b += $signed({1'b0, pixels[(tap+1)*8 +: 8]}) * coefficient(phase, tap);
            end
        end
        always_ff @(posedge clk) begin
            first[0] <= accum_a;
            second[0] <= accum_b;
            for (int stage = 1; stage < 4; ++stage) begin
                first[stage] <= first[stage-1];
                second[stage] <= second[stage-1];
            end
        end
    end
endmodule
