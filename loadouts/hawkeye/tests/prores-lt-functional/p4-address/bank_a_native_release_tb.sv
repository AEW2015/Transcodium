`timescale 1ns/1ps

module bank_a_native_release_tb;
    logic clk = 0, phy_reset_n = 0, cal_success = 0, cal_failed = 0, hmc_ready = 0;
    logic [1:0] txn_valid = 0;
    logic txn_write = 0, compare_warm = 0;
    logic [319:0] txn_payload = 0;
    wire [1:0] public_ready, txn_ready, native_ready, hmc_read, hmc_write, idle;
    wire [319:0] hmc_payload[2];
    int accepted[2], retired[2], discarded[2], peak_run[2], fault_with_debt[2];
    logic [31:0] random_word = 32'h5e7c1f3d;
    always #2.5 clk = !clk;

    bank_a_native_release_control control (
        .a_memory_clk(clk), .a_memory_reset_n(phy_reset_n), .a_cal_success(cal_success), .a_cal_failed(cal_failed),
        .a_amm_ready(hmc_ready), .txn_valid(txn_valid[0]), .txn_write, .txn_payload,
        .a_memory_ready(public_ready[0]), .txn_ready(txn_ready[0]), .a_command_ready(native_ready[0]),
        .a_amm_read(hmc_read[0]), .a_amm_write(hmc_write[0]), .hmc_payload(hmc_payload[0]), .idle(idle[0])
    );
    bank_a_native_release_candidate candidate (
        .a_memory_clk(clk), .a_memory_reset_n(phy_reset_n), .a_cal_success(cal_success), .a_cal_failed(cal_failed),
        .a_amm_ready(hmc_ready), .txn_valid(txn_valid[1]), .txn_write, .txn_payload,
        .a_memory_ready(public_ready[1]), .txn_ready(txn_ready[1]), .a_command_ready(native_ready[1]),
        .a_amm_read(hmc_read[1]), .a_amm_write(hmc_write[1]), .hmc_payload(hmc_payload[1]), .idle(idle[1])
    );

    for (genvar port = 0; port < 2; port++) begin : verify_port
        logic [320:0] pending[$];
        int run_length;
        logic [320:0] oldest;

        always @(posedge clk or negedge phy_reset_n) begin
            if (!phy_reset_n) begin
                discarded[port] += pending.size();
                pending.delete();
                run_length = 0;
            end else begin
                if (hmc_read[port] || hmc_write[port]) begin
                    if (hmc_read[port] && hmc_write[port]) $fatal(1, "one command emitted both HMC strobes");
                    if (!cal_success || cal_failed) $fatal(1, "HMC traffic escaped a calibration drop");
                    if (pending.size() == 0 || {hmc_write[port], hmc_payload[port]} !== pending[0])
                        $fatal(1, "HMC command lost, duplicated or reordered on port %0d", port);
                end
                if (hmc_ready && (hmc_read[port] || hmc_write[port])) begin
                    oldest = pending.pop_front();
                    if (oldest !== {hmc_write[port], hmc_payload[port]}) $fatal(1, "retired unexpected command");
                    retired[port]++;
                    run_length++;
                    if (run_length > peak_run[port]) peak_run[port] = run_length;
                end else run_length = 0;
                if (txn_valid[port] && txn_ready[port]) begin
                    pending.push_back({txn_write, txn_payload});
                    accepted[port]++;
                end
                if ((!cal_success || cal_failed) && pending.size() != 0) fault_with_debt[port]++;
                if (pending.size() > 3) $fatal(1, "native FIFO plus launch exceeded three commands");
            end
        end
    end

    always @(posedge clk) begin
        if (public_ready !== {2{phy_reset_n && cal_success && !cal_failed}})
            $fatal(1, "public Bank A calibrated-ready changed");
        if (compare_warm) begin
            if ({native_ready[0], txn_ready[0], hmc_read[0], hmc_write[0], idle[0]} !==
                {native_ready[1], txn_ready[1], hmc_read[1], hmc_write[1], idle[1]})
                $fatal(1, "warm source or launch timing changed");
            if ((hmc_read[0] || hmc_write[0]) && hmc_payload[0] !== hmc_payload[1])
                $fatal(1, "warm offered DDR command changed");
        end
    end

    task automatic step;
        @(posedge clk);
        #1;
    endtask

    task automatic payload(input int id);
        txn_write = id[0];
        for (int bit_index = 0; bit_index < 320; bit_index++)
            txn_payload[bit_index] = id[bit_index % 16] ^ random_word[bit_index % 32];
    endtask

    task automatic release_with_offer(input int id);
        @(negedge clk);
        cal_success = 1;
        cal_failed = 0;
        hmc_ready = 1;
        phy_reset_n = 1;
        payload(id);
        txn_valid = 2'b11;
        #1;
        if (public_ready !== 2'b11 || native_ready !== 2'b01 || txn_ready !== 2'b01)
            $fatal(1, "expected only private Bank A launch to wait one local release edge");
        step();
        txn_valid = 2'b10;
        #1;
        if (native_ready !== 2'b11 || txn_ready !== 2'b11)
            $fatal(1, "private native launch did not open after exactly one Bank A user edge");
        step();
        txn_valid = 0;
        repeat (5) step();
        if (idle !== 2'b11) $fatal(1, "startup command did not retire on both ports");
        compare_warm = 1;
    endtask

    task automatic fill_under_stall(input int first_id);
        hmc_ready = 0;
        txn_valid = 2'b11;
        for (int index = 0; index < 3; index++) begin
            payload(first_id + index);
            #1;
            if (txn_ready !== 2'b11) $fatal(1, "native input missed a free registered slot");
            step();
        end
        txn_valid = 0;
        #1;
        if (native_ready !== 2'b00 || (!(|hmc_read) && !(|hmc_write)))
            $fatal(1, "did not fill both native queue slots and the pending launch");
    endtask

    initial begin
        repeat (3) step();
        release_with_offer(320);

        txn_valid = 2'b11;
        for (int index = 0; index < 96; index++) begin
            payload(index);
            #1;
            if (txn_ready !== 2'b11) $fatal(1, "added a startup or refill bubble to warm native DDR traffic");
            step();
        end
        txn_valid = 0;
        repeat (5) step();
        if (idle !== 2'b11 || peak_run[0] != 96 || peak_run[1] != 96)
            $fatal(1, "could not retire and refill one command per Bank A clock");

        fill_under_stall(610);
        cal_failed = 1;
        hmc_ready = 1;
        #1;
        if ((|hmc_read) || (|hmc_write) || (|txn_ready) || (|public_ready) || (|idle))
            $fatal(1, "calibration fault did not instantly block acceptance and launch while preserving debt");
        repeat (7) step();
        cal_failed = 0;
        cal_success = 0;
        #1;
        if ((|hmc_read) || (|hmc_write) || (|txn_ready) || (|public_ready))
            $fatal(1, "calibration-success loss did not close Bank A");
        repeat (6) step();
        cal_success = 1;
        repeat (7) step();
        if (idle !== 2'b11) $fatal(1, "calibration recovery failed to drain the original ordered commands");

        for (int index = 0; index < 4096; index++) begin
            random_word = {random_word[30:0], random_word[31] ^ random_word[21] ^ random_word[1] ^ random_word[0]};
            cal_failed = random_word[0] && index % 19 == 1;
            cal_success = (index % 43 >= 4);
            hmc_ready = random_word[2] | random_word[7];
            if (txn_valid == 0) begin
                payload(index + 1000);
                txn_valid = {2{random_word[6] || random_word[12]}};
            end
            #1;
            if (txn_valid[0] && txn_ready[0]) begin
                step();
                txn_valid = 0;
            end else step();
        end
        txn_valid = 0;
        hmc_ready = 1;
        cal_success = 1;
        cal_failed = 0;
        repeat (6) step();
        if (idle !== 2'b11) $fatal(1, "randomly stalled commands failed to drain");

        fill_under_stall(1880);
        compare_warm = 0;
        phy_reset_n = 0;
        #1;
        if ((|public_ready) || (|native_ready) || (|txn_ready) || (|hmc_read) || (|hmc_write) || idle !== 2'b11)
            $fatal(1, "raw PHY reset failed to flush the private native buffer immediately");
        repeat (2) step();
        release_with_offer(1882);
        for (int port = 0; port < 2; port++)
            if (accepted[port] != retired[port] + discarded[port] || discarded[port] != 3 ||
                retired[port] < 1000 || fault_with_debt[port] < 13 || accepted[port] != accepted[0])
                $fatal(1, "incomplete full-rate/reset/calibration coverage on port %0d", port);
        $display("P4_BANK_A_NATIVE_RELEASE_PASS accepted=%0d retired=%0d reset_discarded=%0d fault_cycles_with_debt=%0d peak_full_rate=%0d release_skew_cycles=1",
                 accepted[0], retired[0], discarded[0], fault_with_debt[0], peak_run[0]);
        $finish;
    end

    initial begin
        #30000;
        $fatal(1, "Bank A reset-release replay did not finish");
    end
endmodule
