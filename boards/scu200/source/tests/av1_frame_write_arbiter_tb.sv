`timescale 1ns/1ps

module av1_frame_write_arbiter_tb;
    localparam int BURSTS_PER_LANE = 12;
    localparam logic [63:0] BASE = 64'h88000000;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic [1:0] awvalid = '0, awready, wvalid = '0, wready, wlast = '0, bvalid, bready;
    logic [1:0][63:0] awaddr = '0;
    logic [1:0][7:0] awlen = '0;
    logic [1:0][255:0] wdata = '0;
    logic [1:0][31:0] wstrb = '0;
    logic [1:0][1:0] bresp;
    logic m_axi_awvalid, m_axi_awready, m_axi_wvalid, m_axi_wready, m_axi_wlast;
    logic m_axi_bvalid, m_axi_bready, idle;
    logic [63:0] m_axi_awaddr;
    logic [7:0] m_axi_awlen;
    logic [255:0] m_axi_wdata;
    logic [31:0] m_axi_wstrb;
    logic [1:0] m_axi_bresp;
    av1_frame_write_arbiter dut (.*);

    function automatic logic [63:0] address(input int lane, burst);
        return BASE + (64'(lane) << 22) + 64'(burst * 128);
    endfunction

    function automatic int beats(input int lane, burst);
        return 1 + (burst + lane) % 4;
    endfunction

    function automatic logic [255:0] payload(input int lane, burst, beat);
        logic [31:0] identifier;
        identifier = {19'h41561, 4'(beat), 8'(burst), 1'(lane)};
        return {8{identifier}};
    endfunction

    function automatic logic [31:0] strobe(input int lane, burst, beat);
        return (32'h80000001 | (32'h1e << ((lane + burst + beat) % 25)));
    endfunction

    function automatic logic [1:0] result(input int lane, burst);
        return 2'((burst + 2*lane) % 4);
    endfunction

    task automatic send_lane(input int lane);
        for (int burst = 0; burst < BURSTS_PER_LANE; burst++) begin
            int size, order;
            size = beats(lane, burst);
            order = (lane + burst) % 3;
            fork
                begin : address_channel
                    if (order == 1) repeat (11) @(negedge clk);
                    awaddr[lane] = address(lane, burst);
                    awlen[lane] = 8'(size-1);
                    awvalid[lane] = 1;
                    do @(posedge clk); while (!awready[lane]);
                    @(negedge clk);
                    awvalid[lane] = 0;
                end
                begin : data_channel
                    if (order == 0) repeat (8) @(negedge clk);
                    for (int beat = 0; beat < size; beat++) begin
                        wdata[lane] = payload(lane, burst, beat);
                        wstrb[lane] = strobe(lane, burst, beat);
                        wlast[lane] = beat == size-1;
                        wvalid[lane] = 1;
                        do @(posedge clk); while (!wready[lane]);
                        @(negedge clk);
                        wvalid[lane] = 0;
                        if ((burst+beat) % 4 == 0 && beat < size-1) @(negedge clk);
                    end
                end
            join
        end
    endtask

    int cycles = 0;
    bit hold_responses = 1;
    int head = 0, tail = 0, peak = 0;
    int b_lane [2*BURSTS_PER_LANE], b_due [2*BURSTS_PER_LANE];
    logic [1:0] b_result [2*BURSTS_PER_LANE];
    int next_address [2], next_response [2];
    bit address_pending = 0, data_finished = 0, offer_pending = 0;
    int pending_aw_lane, pending_aw_burst, pending_w_lane, pending_w_burst, pending_owner;
    int next_beat = 0, preferred_lane = 0;
    int aw_first = 0, w_first = 0, contested = 0, b_blocked = 0, same_cycle = 0;
    bit previous_aw_stall = 0, previous_w_stall = 0;
    logic [71:0] previous_aw;
    logic [288:0] previous_w;

    assign m_axi_awready = !reset && cycles % 5 != 1;
    assign m_axi_wready = !reset && cycles % 7 != 3 && cycles % 7 != 4;
    assign m_axi_bvalid = !reset && !hold_responses && tail != head && cycles >= b_due[head];
    assign m_axi_bresp = tail != head ? b_result[head] : 2'b00;
    assign bready[0] = !reset && cycles % 11 >= 4;
    assign bready[1] = !reset && cycles % 13 >= 5;

    always @(posedge clk) if (!reset) begin : scoreboard
        bit take_aw, take_w, take_last, complete_burst, retire_b;
        int aw_lane_seen, aw_burst_seen, w_lane_seen, w_burst_seen, beat_seen, offered_lane;
        take_aw = m_axi_awvalid && m_axi_awready;
        take_w = m_axi_wvalid && m_axi_wready;
        take_last = take_w && m_axi_wlast;
        complete_burst = (address_pending || take_aw) && (data_finished || take_last);
        retire_b = m_axi_bvalid && m_axi_bready;
        cycles <= cycles + 1;

        if (previous_aw_stall && (!m_axi_awvalid || {m_axi_awaddr,m_axi_awlen} !== previous_aw))
            $fatal(1, "AW offer changed under backpressure");
        if (previous_w_stall && (!m_axi_wvalid || {m_axi_wdata,m_axi_wstrb,m_axi_wlast} !== previous_w))
            $fatal(1, "W offer changed under backpressure");
        previous_aw_stall <= m_axi_awvalid && !m_axi_awready;
        previous_w_stall <= m_axi_wvalid && !m_axi_wready;
        previous_aw <= {m_axi_awaddr,m_axi_awlen};
        previous_w <= {m_axi_wdata,m_axi_wstrb,m_axi_wlast};

        if (tail-head > peak) peak <= tail-head;
        if (tail-head == 4 && (m_axi_awvalid || m_axi_wvalid))
            $fatal(1, "A fifth burst bypassed response credit");
        if ((tail != head || offer_pending || (|awvalid) || (|wvalid)) && idle)
            $fatal(1, "Premature idle");
        if (awready == 2'b11 || wready == 2'b11 || bvalid == 2'b11)
            $fatal(1, "Two producers owned a DDR channel");

        aw_lane_seen = m_axi_awvalid ? int'(m_axi_awaddr[22]) : pending_aw_lane;
        aw_burst_seen = m_axi_awvalid ? int'(m_axi_awaddr[21:7]) : pending_aw_burst;
        w_lane_seen = m_axi_wvalid ? int'(m_axi_wdata[0]) : pending_w_lane;
        w_burst_seen = m_axi_wvalid ? int'(m_axi_wdata[8:1]) : pending_w_burst;
        beat_seen = int'(m_axi_wdata[12:9]);
        if (m_axi_awvalid || m_axi_wvalid) begin
            offered_lane = m_axi_awvalid ? aw_lane_seen : w_lane_seen;
            if (m_axi_awvalid && m_axi_wvalid && aw_lane_seen != w_lane_seen)
                $fatal(1, "Different AW and W owners in the same cycle");
            if (offer_pending && offered_lane != pending_owner)
                $fatal(1, "The burst changed owners before both channels completed");
            if (!offer_pending && (&(awvalid | wvalid))) begin
                if (offered_lane != preferred_lane) $fatal(1, "Round robin selected the wrong writer");
                contested <= contested + 1;
            end
            pending_owner <= offered_lane;
            offer_pending <= !complete_burst;
        end

        if (take_aw) begin
            if (address_pending || m_axi_awaddr !== address(aw_lane_seen,next_address[aw_lane_seen]) ||
                aw_burst_seen != next_address[aw_lane_seen] ||
                m_axi_awlen != 8'(beats(aw_lane_seen,aw_burst_seen)-1))
                $fatal(1, "Unexpected AW address or length at beat %h", m_axi_awaddr);
            next_address[aw_lane_seen] <= next_address[aw_lane_seen] + 1;
            pending_aw_lane <= aw_lane_seen;
            pending_aw_burst <= aw_burst_seen;
            address_pending <= !complete_burst;
            if (!(data_finished || take_last)) aw_first <= aw_first + 1;
        end
        if (take_w) begin
            if (data_finished || beat_seen != next_beat ||
                (next_beat != 0 && (w_lane_seen != pending_w_lane || w_burst_seen != pending_w_burst)) ||
                m_axi_wdata !== payload(w_lane_seen,w_burst_seen,beat_seen) ||
                m_axi_wstrb !== strobe(w_lane_seen,w_burst_seen,beat_seen) ||
                m_axi_wlast != (beat_seen == beats(w_lane_seen,w_burst_seen)-1))
                $fatal(1, "Unexpected W owner, beat, strobe, or WLAST");
            pending_w_lane <= w_lane_seen;
            pending_w_burst <= w_burst_seen;
            next_beat <= beat_seen + 1;
            data_finished <= take_last && !complete_burst;
            if (take_last && !(address_pending || take_aw)) w_first <= w_first + 1;
        end
        if (complete_burst) begin
            if (aw_lane_seen != w_lane_seen || aw_burst_seen != w_burst_seen || tail-head >= 4)
                $fatal(1, "AW/W ownership mismatch or queue overflow");
            b_lane[tail] <= aw_lane_seen;
            b_due[tail] <= cycles+4;
            b_result[tail] <= result(aw_lane_seen,aw_burst_seen);
            tail <= tail + 1;
            address_pending <= 0;
            data_finished <= 0;
            next_beat <= 0;
            preferred_lane <= 1-aw_lane_seen;
        end
        if (m_axi_bvalid) begin
            if (bvalid !== (2'b01 << b_lane[head]) || bresp[b_lane[head]] !== b_result[head])
                $fatal(1, "B routed to the wrong client");
            if (!m_axi_bready) b_blocked <= b_blocked + 1;
        end
        if (retire_b) begin
            int lane;
            lane = b_lane[head];
            if (bresp[lane] !== result(lane,next_response[lane]) || !bready[lane])
                $fatal(1, "Unexpected B response or readiness");
            next_response[lane] <= next_response[lane] + 1;
            head <= head + 1;
        end
        if (complete_burst && retire_b) same_cycle <= same_cycle + 1;
    end

    initial begin
        foreach (next_address[lane]) begin
            next_address[lane] = 0;
            next_response[lane] = 0;
        end
        repeat (5) @(negedge clk);
        reset = 0;
        @(negedge clk);
        if (!idle) $fatal(1, "Idle did not assert after reset");
        fork
            send_lane(0);
            send_lane(1);
            begin
                do @(negedge clk); while (tail != 4);
                repeat (21) @(negedge clk);
                if (tail != 4 || head != 0 || idle) $fatal(1, "Write response credit state incorrect");
                hold_responses = 0;
            end
        join
        do @(negedge clk); while (!idle);
        if (head != 2*BURSTS_PER_LANE || tail != head || peak != 4 || aw_first < 2 || w_first < 2 ||
            contested < 2 || b_blocked == 0 || same_cycle == 0 ||
            next_response[0] != BURSTS_PER_LANE || next_response[1] != BURSTS_PER_LANE)
            $fatal(1, "Insufficient arbiter scenario coverage");
        $display("AV1_FRAME_WRITE_ARBITER_PASS bursts=%0d peak=%0d aw_first=%0d w_first=%0d contested=%0d b_stall=%0d push_pop=%0d",
                 head, peak, aw_first, w_first, contested, b_blocked, same_cycle);
        $finish;
    end
    initial #10000 $fatal(1, "AXI write arbiter watchdog");
endmodule
