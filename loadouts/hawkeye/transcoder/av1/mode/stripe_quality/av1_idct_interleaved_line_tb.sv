module av1_idct_interleaved_line_tb #(
    parameter int SIZE = 32
);
    localparam int STAGES = SIZE == 32 ? 9 : 7;
    localparam int GROUPS = 160;
    typedef logic signed [19:0] value_t;
    logic clk = 0;
    logic rst = 1;
    always #5 clk = !clk;

    logic in_valid = 0, in_ready, out_valid, out_ready = 0;
    logic [1:0] input_slot;
    value_t in_samples [0:SIZE-1], out_coeff [0:SIZE-1];
    logic [SIZE-1:0][19:0] sample_bits;
    for (genvar lane = 0; lane < SIZE; ++lane) begin : input_lanes
        assign in_samples[lane] = sample_bits[lane];
    end
    value_t expected [0:3][0:STAGES-1][0:SIZE-1];
    int seen_stage [0:3];
    int issues, compared_stages, stalled_outputs;

    av1_idct_interleaved_line #(.SIZE(SIZE)) dut (.*);

    for (genvar slot = 0; slot < 4; ++slot) begin : reference
        logic ready, valid, start;
        assign start = in_valid && input_slot == 2'(slot);
        value_t result [0:SIZE-1];
        av1_dct_line #(.SIZE(SIZE), .INVERSE(1'b1)) model (
            .clk, .rst, .in_valid(start), .in_ready(ready), .in_cos13(1'b0),
            .in_samples, .out_valid(valid), .out_ready(1'b1), .out_coeff(result)
        );
        always @(posedge clk) begin
            if (!rst) begin
                if (start && !ready) $fatal(1, "reference missed a vector");
                if (valid) expected[slot][STAGES-1] <= result;
                else if (model.working && model.stage != 0)
                    expected[slot][int'(model.stage) - 1] <= result;
            end
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            issues <= 0;
            compared_stages <= 0;
            stalled_outputs <= 0;
            for (int slot = 0; slot < 4; ++slot) seen_stage[slot] <= 0;
        end else begin
            if (dut.issue_valid) begin
                if (int'(dut.issue_slot) != issues % 4 || int'(dut.issue_stage) != (issues % (4 * STAGES)) / 4)
                    $fatal(1, "interleaved stage issue moved");
                issues <= issues + 1;
            end
            if (dut.result_valid) begin
                for (int lane = 0; lane < SIZE; ++lane) begin
                    if (dut.writeback[lane] !== expected[dut.result_slot][seen_stage[dut.result_slot]][lane])
                        $fatal(1, "slot=%d stage=%d lane=%d inverse state mismatch actual=%d expected=%d",
                               dut.result_slot, seen_stage[dut.result_slot], lane, dut.writeback[lane], expected[dut.result_slot][seen_stage[dut.result_slot]][lane]);
                end
                seen_stage[dut.result_slot] <= seen_stage[dut.result_slot] == STAGES - 1 ?
                                               0 : seen_stage[dut.result_slot] + 1;
                compared_stages <= compared_stages + 1;
            end
            if (out_valid && !out_ready) stalled_outputs <= stalled_outputs + 1;
        end
    end

    task automatic send_group(input int block);
        for (int slot = 0; slot < 4; ++slot) begin
            if ((block + slot) % 3 == 0) @(negedge clk);
            #1;
            if (!in_ready) $fatal(1, "inverse input slots were unavailable");
            for (int lane = 0; lane < SIZE; ++lane) begin
                case (block % 8)
                    0: sample_bits[lane] = '0;
                    1: sample_bits[lane] = lane % 2 == 0 ? 20'sd32767 : -20'sd32768;
                    2: sample_bits[lane] = lane == slot ? -20'sd32768 : '0;
                    3: sample_bits[lane] = lane == SIZE - slot - 1 ? 20'sd32767 : '0;
                    default: sample_bits[lane] = value_t'($signed(16'($urandom)));
                endcase
            end
            input_slot = 2'(slot);
            in_valid = 1;
            @(negedge clk);
            in_valid = 0;
        end
    endtask

    initial begin
        repeat (2) @(negedge clk);
        rst = 0;
        send_group(11);
        repeat (8) @(negedge clk);
        if (!dut.result_valid || !dut.operand_valid) $fatal(1, "reset did not overlap active pipeline stages");
        rst = 1;
        @(negedge clk);
        rst = 0;
        #1;
        if (!in_ready || out_valid || dut.operand_valid || dut.result_valid)
            $fatal(1, "reset did not empty the tagged stages");

        for (int block = 0; block < GROUPS; ++block) begin
            int before_issue;
            before_issue = issues;
            send_group(block);
            repeat (4 * STAGES + 2) @(negedge clk);
            if (issues != before_issue + 4 * STAGES || !out_valid)
                $fatal(1, "inverse issue pipeline inserted a bubble");
            for (int slot = 0; slot < 4; ++slot) begin
                repeat ((block + slot) % 3 + 1) begin
                    if (!out_valid || out_coeff !== expected[slot][STAGES-1])
                        $fatal(1, "inverse slot retirement changed under stalls");
                    @(negedge clk);
                end
                out_ready = 1;
                @(negedge clk);
                out_ready = 0;
            end
            if (out_valid || !in_ready) $fatal(1, "inverse slot count differs");
        end
        if (stalled_outputs == 0) $fatal(1, "missing output stall coverage");
        $display("IDCT_STAGES_EXACT size=%d groups=%d compared_stages=%d compared_lanes=%d stalled_outputs=%d",
                 SIZE, GROUPS, compared_stages, compared_stages * SIZE, stalled_outputs);
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1, "inverse stage regression timed out");
    end
endmodule
