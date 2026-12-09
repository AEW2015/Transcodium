`timescale 1ns/1ps

module p1_bank_a_reset_read_drain_tb;
    logic clk = 0, phy_reset_n = 0, cal_success = 0, cal_failed = 0, hmc_ready = 0;
    logic return_enable = 0, arvalid = 0, rready = 0, done = 0;
    logic [63:0] araddr = 0;
    logic [6:0] arid = 0;
    localparam logic [7:0] COUNT = 8'd7;
    wire [1:0] calibrated, arready, rvalid, rlast, idle, hmc_read, hmc_write;
    wire [1:0] rresp[2];
    wire [6:0] rid[2], burst[2];
    wire [24:0] native_address[2];
    wire [255:0] rdata[2];
    logic [1:0] memory_valid = 0;
    logic [255:0] memory_data[2];
    int ar_seen[2], issued[2], retired[2], quarters[2], held[2], reset_native_debt[2];
    always #2.5 clk = !clk;

    p1_e049_read_drain_control control (
        .a_memory_clk(clk), .a_memory_reset_n(phy_reset_n), .a_cal_success(cal_success), .a_cal_failed(cal_failed),
        .a_amm_ready(hmc_ready), .a_amm_readdatavalid(memory_valid[0]), .a_amm_readdata(memory_data[0]),
        .a_arvalid(arvalid), .a_rready(rready), .a_araddr(araddr), .a_arlen(COUNT), .a_arid(arid),
        .a_memory_ready(calibrated[0]), .a_arready(arready[0]), .a_rvalid(rvalid[0]), .a_rlast(rlast[0]),
        .a_idle(idle[0]), .a_amm_read(hmc_read[0]), .a_amm_write(hmc_write[0]), .a_rresp(rresp[0]),
        .a_rid(rid[0]), .a_amm_burstcount(burst[0]), .a_amm_address(native_address[0]), .a_rdata(rdata[0])
    );
    p1_e049_read_drain_candidate candidate (
        .a_memory_clk(clk), .a_memory_reset_n(phy_reset_n), .a_cal_success(cal_success), .a_cal_failed(cal_failed),
        .a_amm_ready(hmc_ready), .a_amm_readdatavalid(memory_valid[1]), .a_amm_readdata(memory_data[1]),
        .a_arvalid(arvalid), .a_rready(rready), .a_araddr(araddr), .a_arlen(COUNT), .a_arid(arid),
        .a_memory_ready(calibrated[1]), .a_arready(arready[1]), .a_rvalid(rvalid[1]), .a_rlast(rlast[1]),
        .a_idle(idle[1]), .a_amm_read(hmc_read[1]), .a_amm_write(hmc_write[1]), .a_rresp(rresp[1]),
        .a_rid(rid[1]), .a_amm_burstcount(burst[1]), .a_amm_address(native_address[1]), .a_rdata(rdata[1])
    );

    function automatic logic [255:0] content(input logic [24:0] address);
        for (int lane = 0; lane < 8; ++lane)
            content[32*lane+:32] = 32'h4af76e11 ^ {7'd0, address} ^ (32'h140027 * lane);
    endfunction

    typedef struct packed {
        logic [24:0] address;
        logic [6:0] id;
        logic quarter_end, last;
    } beat_t;

    for (genvar port = 0; port < 2; ++port) begin : replay
        logic [24:0] pending_native[$], expected_native[$], native_head;
        beat_t expected_axi[$], accepted;

        always @(negedge clk) begin
            memory_valid[port] = phy_reset_n && return_enable && pending_native.size() != 0;
            memory_data[port] = memory_valid[port] ? content(pending_native[0]) : '0;
        end

        always @(posedge clk or negedge phy_reset_n) begin
            if (!phy_reset_n) begin
                reset_native_debt[port] += pending_native.size();
                pending_native.delete();
                expected_native.delete();
                expected_axi.delete();
            end else begin
                if (arvalid && arready[port]) begin
                    ++ar_seen[port];
                    for (int beat = 0; beat <= int'(COUNT); ++beat) begin
                        accepted.address = araddr[29:5] + 25'(beat);
                        accepted.id = arid;
                        accepted.quarter_end = (beat % 2) == 1;
                        accepted.last = beat == int'(COUNT);
                        expected_native.push_back(accepted.address);
                        expected_axi.push_back(accepted);
                    end
                end
                if (memory_valid[port]) begin
                    if (pending_native.size() == 0) $fatal(1, "memory return lost its native credit");
                    native_head = pending_native.pop_front();
                    if (memory_data[port] != content(native_head)) $fatal(1, "wrong ordered HMC response");
                end
                if (hmc_write[port] || ((!cal_success || cal_failed) && hmc_read[port]))
                    $fatal(1, "read drain emitted a write or ignored its live calibration gate");
                if (hmc_read[port]) begin
                    if (expected_native.size() == 0 || native_address[port] != expected_native[0] || burst[port] != 1)
                        $fatal(1, "native quarter-request word was lost, duplicated or reordered");
                    if (hmc_ready) begin
                        native_head = expected_native.pop_front();
                        pending_native.push_back(native_head);
                        ++issued[port];
                    end
                end
                if (rvalid[port]) begin
                    if (expected_axi.size() == 0 || rid[port] != expected_axi[0].id || rlast[port] != expected_axi[0].last ||
                        rresp[port] != 0 || rdata[port] != content(expected_axi[0].address))
                        $fatal(1, "AXI return lost its original tag, address data, RLAST or success state");
                    if (rready) begin
                        accepted = expected_axi.pop_front();
                        ++retired[port];
                        if (accepted.quarter_end) ++quarters[port];
                    end else ++held[port];
                end
            end
        end
    end

    always @(posedge clk) begin
        if (calibrated != {2{phy_reset_n && cal_success && !cal_failed}} || arready[0] != arready[1])
            $fatal(1, "public calibration or address capture timing changed");
        if (phy_reset_n && ({rvalid[0], hmc_read[0]} != {rvalid[1], hmc_read[1]} ||
                           (candidate.a_native_reset_n && idle[0] != idle[1])))
            $fatal(1, "warm or queued startup read aperture changed");
    end

    task automatic step;
        @(posedge clk);
        #1;
    endtask

    task automatic release_bank;
        @(negedge clk);
        cal_success = 1;
        cal_failed = 0;
        phy_reset_n = 1;
        #1;
        if (calibrated != 2'b11 || arready != 2'b11) $fatal(1, "private native reset delayed the public aperture");
    endtask

    task automatic request(input int id, input int address);
        int goal;
        goal = ar_seen[0] + 1;
        arid = 7'(id);
        araddr = 64'(address);
        arvalid = 1;
        for (int cycle = 0; cycle < 180 && ar_seen[0] < goal; ++cycle) step();
        if (ar_seen[0] != goal || ar_seen[1] != goal) $fatal(1, "public address capture failed");
        arvalid = 0;
    endtask

    initial begin
        repeat (4) step();
        hmc_ready = 1;
        release_bank();
        for (int group = 0; group < 4; ++group) request(16 + group, 4096 + 416 * group);
        repeat (20) step();
        if (issued[0] < 8 || retired[0] != 0 || idle != 0) $fatal(1, "read drain did not fund outstanding returns");
        cal_failed = 1;
        return_enable = 1;
        repeat (10) begin
            step();
            if (calibrated != 0 || arready != 0 || hmc_read != 0 || idle != 0)
                $fatal(1, "calibration fault left a native launch or reported idle with debt");
        end
        cal_failed = 0;
        for (int cycle = 0; cycle < 250 && (retired[0] < 32 || idle != 2'b11); ++cycle) begin
            hmc_ready = cycle % 5 != 0;
            rready = cycle % 7 >= 2;
            step();
        end
        if (retired[0] != 32 || retired[1] != 32 || quarters[0] != 16 || quarters[1] != 16 || idle != 2'b11)
            $fatal(1, "four 256-byte requests did not retire in exact quarter/last order");

        hmc_ready = 1;
        rready = 0;
        return_enable = 0;
        request(40, 8192);
        repeat (16) step();
        if (issued[0] <= 32 || idle != 0) $fatal(1, "raw reset scenario did not fund in-flight reads");
        @(negedge clk);
        phy_reset_n = 0;
        #1;
        if (calibrated != 0 || arready != 0 || hmc_read != 0 || rvalid != 0)
            $fatal(1, "raw reset did not immediately clear public and private ownership");
        repeat (3) step();
        release_bank();
        return_enable = 1;
        rready = 1;
        request(58, 12288);
        for (int cycle = 0; cycle < 150 && (retired[0] < 40 || idle != 2'b11); ++cycle) step();
        if (retired[0] != 40 || retired[1] != 40 || quarters[0] != 20 || quarters[1] != 20 || idle != 2'b11 ||
            ar_seen[0] != 6 || ar_seen[1] != 6 || reset_native_debt[0] < 1 || reset_native_debt[0] != reset_native_debt[1] ||
            held[0] < 1 || held[0] != held[1]) $fatal(1, "reset/retry, output backpressure or drain coverage differs");
        done = 1;
        $display("P1_E049_BANK_A_READ_DRAIN_PASS requests=%0d returned_beats=%0d returned_quarters=%0d reset_native_debt=%0d held_returns=%0d",
                 ar_seen[0], retired[0], quarters[0], reset_native_debt[0], held[0]);
    end
endmodule
