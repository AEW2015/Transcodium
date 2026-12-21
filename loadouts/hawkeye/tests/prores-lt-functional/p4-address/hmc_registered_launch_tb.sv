module hmc_registered_launch_tb;
    localparam int WIDTH = 320;
    logic clk = 0;
    always #5 clk = !clk;

    logic reset_n = 1;
    logic calibrated = 0;
    logic command_valid = 0;
    logic command_write = 0;
    logic [WIDTH-1:0] command_payload = 0;
    logic command_ready;
    logic hmc_ready = 0;
    logic hmc_read, hmc_write;
    logic [WIDTH-1:0] hmc_payload;
    logic empty;
    hawkeye_emif_registered_launch dut (.*);

    bit held = 0;
    bit held_write = 0;
    logic [WIDTH-1:0] held_payload = 0;
    int cycle = 0;
    int next_id = 0;
    int accepted = 0;
    int issued = 0;
    int retired_and_refilled = 0;
    int stalled = 0;
    int paused_by_calibration = 0;
    int cancelled = 0;
    int consecutive = 0;
    int peak_consecutive = 0;

    task automatic tick(input bit running, input bit ready, input bit demand, input bit reset);
        bit issue, take;
        logic [31:0] sequence_word;
        @(negedge clk);
        reset_n = !reset;
        calibrated = running && reset_n;
        hmc_ready = ready;
        sequence_word = 32'(next_id) ^ (32'h4d3a_1ec7 * 32'(next_id >> 1));
        command_valid = demand;
        command_write = next_id[0];
        for (int word = 0; word < WIDTH / 32; word++)
            command_payload[word * 32 +: 32] = sequence_word ^ (32'h2730_198b * 32'(word + 1));
        #1;
        cycle++;
        if (reset && held) begin
            cancelled++;
            held = 0;
        end
        issue = calibrated && held && ready;
        take = calibrated && demand && (!held || ready);
        if (empty != !held || command_ready != (calibrated && (!held || ready)) ||
            hmc_read != (calibrated && held && !held_write) ||
            hmc_write != (calibrated && held && held_write) ||
            (held && hmc_payload != held_payload))
            $fatal(1, "cycle %0d: HMC strobe, occupancy or payload differs", cycle);
        if (held && calibrated && !ready) stalled++;
        if (held && !calibrated) paused_by_calibration++;
        if (issue) begin
            issued++;
            held = 0;
            consecutive++;
            if (consecutive > peak_consecutive) peak_consecutive = consecutive;
        end else begin
            consecutive = 0;
        end
        if (take) begin
            accepted++;
            if (issue) retired_and_refilled++;
            held = 1;
            held_write = command_write;
            held_payload = command_payload;
            next_id++;
        end
        @(posedge clk);
        #1;
    endtask

    initial begin
        tick(0, 0, 0, 1);
        for (int loop = 0; loop < 80; loop++)
            tick(1, 1, 1, 0);
        tick(1, 1, 0, 0);
        if (issued != 80 || peak_consecutive != 80)
            $fatal(1, "a launch bubble interrupted the full-rate native command stream");

        tick(1, 0, 1, 0);
        repeat (4) tick(1, 0, 1, 0);
        repeat (9) tick(0, 1, 1, 0);
        tick(1, 1, 0, 0);

        tick(1, 0, 1, 0);
        tick(0, 1, 1, 1);
        tick(1, 1, 0, 0);
        for (int loop = 0; loop < 800; loop++)
            tick(loop % 13 >= 2, loop % 11 < 6, loop % 7 != 0, loop % 151 == 150);
        tick(1, 1, 0, 0);
        tick(1, 1, 0, 0);
        if (held || accepted != issued + cancelled || cancelled < 1 || stalled < 50 ||
            paused_by_calibration < 9 || retired_and_refilled < 200)
            $fatal(1, "incomplete native command coverage or count mismatch");
        $display("HMC_LAUNCH_PASS cycles=%0d accepted=%0d issued=%0d refill=%0d stalled=%0d cal_pause=%0d cancelled=%0d peak=%0d",
                 cycle, accepted, issued, retired_and_refilled, stalled, paused_by_calibration, cancelled, peak_consecutive);
        $finish;
    end
endmodule
