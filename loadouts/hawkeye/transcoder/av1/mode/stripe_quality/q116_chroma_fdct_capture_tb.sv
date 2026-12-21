/* verilator lint_off BLKSEQ */
module q116_chroma_fdct_capture_tb;
    timeunit 1ns;
    timeprecision 1ps;

    localparam int GROUPS = 64, BLOCKS = 4;
    typedef struct packed {
        logic [4:0] x, y;
        logic last;
        logic [4*21-1:0] levels, reconstruction;
    } coeff_t;
    logic clk = 0, rst = 1;
    logic [1:0] pixel_valid, pixel_ready, coeff_valid, coeff_ready, coeff_last, raw_last_fire;
    logic [31:0] samples [2], predictors [2];
    logic [7:0] dc_qindex [2], ac_qindex [2];
    logic [5:0] frequency_count [2];
    logic [4:0] x [2], y [2];
    logic signed [20:0] levels [2][0:3], dequant [2][0:3];
    int tick, sent [2], retired [2], raw_blocks [2], finish [2][BLOCKS];
    int input_stalls [2], output_stalls [2], progress [2];
    int wanted = 0;
    bit stalls, abort_case;
    bit [1:0] accepted, held_output;
    coeff_t transaction [2], held [2], trace [2][GROUPS*BLOCKS];

    av1_transform_quantize_control #(.SIZE(16)) control (
        .clk, .rst, .pixel_valid(pixel_valid[0]), .pixel_ready(pixel_ready[0]),
        .samples(samples[0]), .predictors(predictors[0]), .dc_qindex(dc_qindex[0]), .ac_qindex(ac_qindex[0]),
        .frequency_count(frequency_count[0]), .coeff_valid(coeff_valid[0]), .coeff_ready(coeff_ready[0]),
        .frequency_x(x[0]), .frequency_y(y[0]), .coeff_last(coeff_last[0]), .level(levels[0]), .dequant(dequant[0])
    );
    av1_transform_quantize #(.SIZE(16)) candidate (
        .clk, .rst, .pixel_valid(pixel_valid[1]), .pixel_ready(pixel_ready[1]),
        .samples(samples[1]), .predictors(predictors[1]), .dc_qindex(dc_qindex[1]), .ac_qindex(ac_qindex[1]),
        .frequency_count(frequency_count[1]), .coeff_valid(coeff_valid[1]), .coeff_ready(coeff_ready[1]),
        .frequency_x(x[1]), .frequency_y(y[1]), .coeff_last(coeff_last[1]), .level(levels[1]), .dequant(dequant[1])
    );
    assign raw_last_fire[0] = control.raw_valid && control.raw_ready && control.raw_last;
    assign raw_last_fire[1] = candidate.raw_valid && candidate.raw_ready && candidate.raw_last;

    always #4ns clk = !clk;
    for (genvar variant = 0; variant < 2; ++variant) begin : probes
        for (genvar lane = 0; lane < 4; ++lane) begin : words
            // Fixed boundary cases and signed residuals in both directions.
            assign samples[variant][8*lane+:8] = sent[variant] % 7 == 0 ? (lane[0] ? 8'd0 : 8'd255) :
                  8'(sent[variant]*181 + sent[variant]/13 + lane*97 + int'(stalls)*31);
            assign predictors[variant][8*lane+:8] = sent[variant] % 7 == 0 ? (lane[0] ? 8'd255 : 8'd0) :
                  8'(sent[variant]/11 + lane*53 + int'(stalls)*71 + 17);
            assign transaction[variant].levels[lane*21+:21] = levels[variant][lane];
            assign transaction[variant].reconstruction[lane*21+:21] = dequant[variant][lane];
        end
        assign dc_qindex[variant] = 8'(116 + (sent[variant]/GROUPS)*9);
        assign ac_qindex[variant] = 8'(129 - (sent[variant]/GROUPS)*7);
        assign frequency_count[variant] = 6'(16 - (sent[variant]/GROUPS)*2);
        assign {transaction[variant].x, transaction[variant].y, transaction[variant].last} =
                {x[variant], y[variant], coeff_last[variant]};
    end

    always @(negedge clk) begin
        for (int variant = 0; variant < 2; ++variant) begin
            if (rst) pixel_valid[variant] = 0;
            else if (!pixel_valid[variant] || accepted[variant])
                pixel_valid[variant] = sent[variant] < wanted && (!stalls || ((tick*5 + 11) % 17) >= 5);
            coeff_ready[variant] = !rst && (!stalls || ((tick*3 + 5) % 19) >= 7);
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            tick = 0;
            sent = '{default: 0};
            retired = '{default: 0};
            raw_blocks = '{default: 0};
            input_stalls = '{default: 0};
            output_stalls = '{default: 0};
            progress = '{default: 0};
            held_output = 0;
            accepted = 0;
        end else begin
            ++tick;
            for (int variant = 0; variant < 2; ++variant) begin
                accepted[variant] = pixel_valid[variant] && pixel_ready[variant];
                if (accepted[variant]) begin
                    if (sent[variant] % GROUPS == 0 && raw_blocks[variant] != sent[variant]/GROUPS)
                        $fatal(1, "following block entered before its qindex could be captured");
                    if (!stalls && sent[variant] % GROUPS != 0 && tick != progress[variant]+1)
                        $fatal(1, "capture lost one-group-per-clock input service");
                    progress[variant] = tick;
                    ++sent[variant];
                end
                if (raw_last_fire[variant]) ++raw_blocks[variant];
                if (pixel_valid[variant] && !pixel_ready[variant]) ++input_stalls[variant];
                if (held_output[variant] && (!coeff_valid[variant] || held[variant] != transaction[variant]))
                    $fatal(1, "quantized output changed under backpressure");
                held[variant] = transaction[variant];
                held_output[variant] = coeff_valid[variant] && !coeff_ready[variant];
                if (held_output[variant]) ++output_stalls[variant];
                if (coeff_valid[variant] && coeff_ready[variant]) begin
                    if (abort_case) $fatal(1, "aborted block leaked a coefficient");
                    if (retired[variant] >= wanted || x[variant] != 5'((retired[variant] % 4)*4) ||
                        y[variant] != 5'((retired[variant] % GROUPS)/4) ||
                        coeff_last[variant] != (retired[variant] % GROUPS == GROUPS-1))
                        $fatal(1, "coefficient coordinates or block ownership changed");
                    trace[variant][retired[variant]] = transaction[variant];
                    if (coeff_last[variant]) finish[variant][retired[variant]/GROUPS] = tick;
                    ++retired[variant];
                end
            end
        end
    end

    task automatic reset();
        @(negedge clk);
        #1ns rst = 1;
        repeat (4) @(negedge clk);
        #1ns rst = 0;
    endtask

    task automatic compare(input bit stalled);
        stalls = stalled;
        abort_case = 0;
        wanted = GROUPS*BLOCKS;
        reset();
        wait (retired[0] == wanted && retired[1] == wanted);
        @(negedge clk);
        if (sent[0] != wanted || sent[1] != wanted || input_stalls[0] == 0 || input_stalls[1] == 0 ||
            (stalled && (output_stalls[0] == 0 || output_stalls[1] == 0)))
            $fatal(1, "incomplete sample or backpressure coverage");
        for (int index = 0; index < wanted; ++index)
            if (trace[0][index] !== trace[1][index]) $fatal(1, "different quantized coefficient group %0d", index);
        for (int block = 0; block < BLOCKS; ++block) begin
            if (!stalled && finish[1][block]-finish[0][block] != block+1)
                $fatal(1, "extra unstalled latency differs from one cycle per block");
            $display("Q116_CAPTURE_BLOCK %0d %0d %0d %0d", stalled, block, finish[0][block], finish[1][block]);
        end
        $display("Q116_CAPTURE %0d %0d %0d %0d %0d %0d", stalled, wanted,
                 input_stalls[0], input_stalls[1], output_stalls[0], output_stalls[1]);
    endtask

    initial begin
        wanted = GROUPS;
        abort_case = 1;
        reset();
        wait (sent[0] == GROUPS && sent[1] == GROUPS);
        // Drive reset in the aperture between acceptance and the candidate's
        // final residual write. No held block may be published after restart.
        #1ns;
        if (!candidate.transform.core.chroma_capture.pending_last) $fatal(1, "missed final staged group");
        rst = 1;
        wanted = 0;
        repeat (4) @(negedge clk);
        #1ns rst = 0;
        repeat (1600) @(negedge clk);
        compare(0);
        compare(1);
        $display("Q116_CAPTURE_PASS staged-last reset and exact recovery");
        $finish;
    end
    initial begin
        #200us;
        $fatal(1, "forward capture differential watchdog");
    end
endmodule
/* verilator lint_on BLKSEQ */
