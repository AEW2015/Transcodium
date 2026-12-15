`timescale 1ns/1ps
// PCIE4CE requester stream model. All requests in a trial are accepted in
// address order, with a configurable minimum response latency. This model
// covers a split 64+64 completion sharing one straddled beat.
module window_tb #(parameter int WINDOW = 1);
    logic clk = 0, rst = 1;
    always #4 clk = !clk;
    logic rx_request_valid = 0, rx_request_slot = 0;
    logic [63:0] rx_request_address;
    logic [31:0] rx_request_bytes;
    wire rx_request_ready, rx_beat_valid, rx_beat_last, rx_done_valid, rx_done_slot;
    wire [255:0] rx_beat_data;
    wire [31:0] rx_beat_keep, rx_transferred_bytes;
    wire [7:0] rx_status;
    wire [255:0] rq_data;
    wire [61:0] rq_user;
    wire [7:0] rq_keep;
    wire rq_valid, rq_last, rc_pending, requester_idle;
    logic [255:0] rc_data;
    logic [42:0] rc_user;
    logic rc_valid = 0, rx_done_ready = 0;
    wire telemetry_rx_rc_terminal;
    int cycle = 0;
    wire rq_ready = cycle % 7 != 0;
    wire rx_beat_ready = cycle % 9 >= 2;
    queued_packet_requester #(.MAX_RX_REQUEST(128), .READ_WINDOW(WINDOW)) dut (
        .clk, .rst, .stop_admission(1'b0), .requester_idle, .rc_pending,
        .rx_request_valid, .rx_request_slot, .rx_request_ready, .rx_request_address, .rx_request_bytes,
        .rx_beat_valid, .rx_beat_last, .rx_beat_data, .rx_beat_keep, .rx_beat_ready,
        .rx_done_valid, .rx_done_ready, .rx_done_slot, .rx_status, .rx_transferred_bytes,
        .tx_request_valid(1'b0), .tx_request_slot(1'b0), .tx_request_address(64'b0), .tx_request_bytes(32'b0),
        .tx_beat_valid(1'b0), .tx_beat_last(1'b0), .tx_store_failed(1'b0), .tx_beat_data(256'b0),
        .tx_beat_keep(32'b0), .tx_fence_ready(1'b1),
        .rq_data, .rq_user, .rq_keep, .rq_valid, .rq_last, .rq_ready,
        .rc_data, .rc_user, .rc_valid, .telemetry_rx_rc_terminal
    );

    int issued, completed, peak, received, padded, latency, count[128], due[128];
    logic [63:0] addr[128];
    logic [7:0] tag[128];
    logic corrupt, stalled;
    logic [288:0] held;
    function automatic [7:0] sample(input logic [63:0] a);
        return rx_request_bytes == 4 ? 8'(32'h356d6163 >> (a[1:0]*8)) :
               a[7:0] ^ a[15:8] ^ {a[4:0],a[7:5]};
    endfunction

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (cycle > 80000) $fatal(1,"Watchdog issued=%d completed=%d bytes=%d",issued,completed,received);
        if (rst) stalled <= 0;
        else begin
            if (rq_valid && rq_ready) begin
                int n;
                n = 4 * rq_data[74:64];
                if (issued >= 128 || issued-completed >= WINDOW || rq_data[103:96] >= WINDOW ||
                    rq_data[78:75] != 0 || !rq_last || rq_keep != 8'h0f || rq_user[7:0] != 8'hff ||
                    rq_data[63:0] != rx_request_address+padded || n == 0 || n%32 ||
                    rq_data[6:0]+n > 128 || rq_data[11:0]+n > 4096)
                    $fatal(1, "Bad read request %d",issued);
                addr[issued] <= rq_data[63:0];
                count[issued] <= n;
                tag[issued] <= rq_data[103:96];
                due[issued] <= cycle+latency;
                issued <= issued + 1;
                padded <= padded+n;
                if (peak < issued+1-completed) peak <= issued+1-completed;
            end
            if (telemetry_rx_rc_terminal) completed <= completed + 1;
            if (stalled && (!rx_beat_valid || held !== {rx_beat_data,rx_beat_keep,rx_beat_last}))
                $fatal(1,"Unstable RX under backpressure");
            stalled <= rx_beat_valid && !rx_beat_ready;
            held <= {rx_beat_data,rx_beat_keep,rx_beat_last};
            if (rx_beat_valid && rx_beat_ready) begin
                if (corrupt || rx_beat_last !== (received + 32 >= rx_request_bytes))
                    $fatal(1,"Unexpected RX or last");
                for (int b=0; b<32; b++)
                    if (rx_beat_keep[b] !== (received+b < rx_request_bytes) ||
                        (rx_beat_keep[b] && rx_beat_data[b*8+:8] !== sample(rx_request_address+received+b)))
                        $fatal(1,"Data or keep mismatch at %d",received+b);
                received <= received + $countones(rx_beat_keep);
            end
        end
    end

    // Return an RC packet as header and contiguous payload. The first 64
    // bytes of each full request end in lanes 0..2 of the third beat. Its
    // continuation header starts at lane 4, followed by four payload bytes.
    task automatic completion(input int index);
        int offset, size, sent, first, n;
        logic [95:0] header;
        offset = 0;
        while (offset < count[index]) begin
            size = count[index]-offset;
            if (size > 64) size = 64;
            header = 0;
            header[11:0] = addr[index]+offset;
            header[28:16] = count[index]-offset + (corrupt ? 4 : 0);
            header[30] = offset+size == count[index];
            header[42:32] = size/4;
            header[71:64] = tag[index];
            sent = 0;
            if (offset == 0) begin
                rc_data = 0;
                rc_user = 0;
                rc_data[95:0] = header;
                first = 12;
            end else begin
                rc_data[223:128] = header;
                first = 28;
            end
            rc_user[32] = 1;
            while (sent < size) begin
                n = size-sent < 32-first ? size-sent : 32-first;
                for (int b=0; b<n; b++) begin
                    rc_data[8*(first+b)+:8] = sample(addr[index]+offset+sent+b);
                    rc_user[first+b] = 1;
                end
                sent += n;
                if (sent == size) begin
                    rc_user[34] = 1;
                    rc_user[37:35] = (first+n)/4-1;
                end
                if (sent < size || offset+size == count[index]) begin
                    rc_valid = 1;
                    @(negedge clk);
                    rc_valid = 0;
                    rc_data = 0;
                    rc_user = 0;
                    first = 0;
                end
            end
            offset += size;
        end
    endtask

    task automatic trial(input logic [63:0] start, input int bytes, delay_cycles, input bit fail);
        int t0, replied, elapsed;
        // Align both periodic stall patterns before every measurement.
        while (cycle%63 != 0) @(negedge clk);
        if (!rx_request_ready || !requester_idle) $fatal(1,"Requester not ready");
        rx_request_address = start;
        rx_request_bytes = bytes;
        rx_request_slot = !rx_request_slot;
        corrupt = fail;
        latency = delay_cycles;
        issued = 0;
        completed = 0;
        padded = 0;
        peak = 0;
        received = 0;
        replied = 0;
        rx_request_valid = 1;
        t0 = cycle;
        @(negedge clk);
        rx_request_valid = 0;
        while (!rx_done_valid) begin
            if (bytes == 5001 && WINDOW > 1) begin
                // These 40 requests return in swapped pairs. Delivery to
                // the consumer must remain in strictly increasing order.
                if (replied+1 < issued && cycle >= due[replied+1]) begin
                    completion(replied+1);
                    completion(replied);
                    replied += 2;
                end else @(negedge clk);
            end else if (replied < issued && cycle >= due[replied]) begin
                completion(replied);
                replied++;
            end else @(negedge clk);
        end
        elapsed = cycle-t0;
        if (bytes == 8192 && (peak != WINDOW || issued != 64)) $fatal(1, "Read window did not fill");
        repeat (3) begin
            if (!rx_done_valid || rx_status !== (fail ? 8'd2 : 8'd0) || rc_pending ||
                padded != ((bytes+31) & ~31) || rx_done_slot !== rx_request_slot ||
                issued != replied || completed != issued || rx_transferred_bytes !== received ||
                received != (fail ? 0 : bytes)) $fatal(1,"Bad completion or premature release");
            @(negedge clk);
        end
        rx_done_ready = 1;
        @(negedge clk);
        rx_done_ready = 0;
        $display("RX window=%0d bytes=%0d latency=%0d issued=%0d peak=%0d cycles=%0d status=%0d",
                 WINDOW,bytes,latency,issued,peak,elapsed,rx_status);
    endtask

    initial begin
        repeat (4) @(negedge clk);
        rst = 0;
        @(negedge clk);
        trial(64'h14_0000_0000,4,32,0);         // cam5 command, four logical bytes
        trial(64'h14_0000_0fa0,5001,32,0);      // split, 4 KiB boundary and partial final beat
        trial(64'h14_0000_1000,128,32,1);       // wrong completion byte count
        trial(64'h14_0000_2000,8192,32,0);      // next command must still succeed
        trial(64'h14_0000_4000,8192,128,0);
        trial(64'h14_0000_6000,8192,160,0);
        $display("RX_WINDOW_PASS window=%0d", WINDOW);
        $finish;
    end
endmodule
