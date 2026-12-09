`timescale 1ns/1ps
// Behavioral shared DDR. The client clocks deposit ordered AXI requests in
// bounded queues. A third clock arbitrates one aggregate 256-bit data beat
// per service slot across both clients and both directions.
module queued_shared_ddr_model #(
    parameter logic [63:0] FRAME_BASE = 64'h90000000,
    parameter int PACKET_BYTES = 1024*1024,
    parameter int INPUT_WRITE_BURST_BEATS = 1,
    parameter int FRAME_WRITE_BURST_BEATS = 1,
    parameter int FRAME_READ_CREDITS = 1
) (
    input logic reset, memory_clk,
    input logic [1:0] client_clk,
    input logic [1:0] arvalid, output logic [1:0] arready,
    input logic [1:0][63:0] araddr, input logic [1:0][7:0] arlen,
    output logic [1:0] rvalid, input logic [1:0] rready,
    output logic [1:0][255:0] rdata,
    output logic [1:0] rlast,
    input logic [1:0] awvalid, output logic [1:0] awready,
    input logic [1:0][63:0] awaddr, input logic [1:0][7:0] awlen,
    input logic [1:0] wvalid, output logic [1:0] wready,
    input logic [1:0][255:0] wdata, input logic [1:0][31:0] wstrb,
    input logic [1:0] wlast,
    output logic [1:0] bvalid, input logic [1:0] bready,
    output int reserved_slots, contested_slots, mixed_client_slots,
    output int packet_read_beats, packet_write_beats, frame_read_beats, frame_write_beats
);
    localparam logic [63:0] PACKET_BASE = 64'h80000000;
    localparam int FRAME_BYTES = 32*1024*1024;
    localparam int DEPTH = 16;
    localparam int READ_LATENCY = 9;
    localparam int RESPONSE_LATENCY = 4;
    localparam int RESERVATION = 96;
    localparam int RESERVATION_PERIOD = 1024;
    localparam int RD = 0, WR = 1;

    typedef logic [4:0] cursor_t;
    logic [255:0] memory [0:(PACKET_BYTES+FRAME_BYTES)/32-1];
    cursor_t aw_tail [2], aw_head [2], w_tail [2], w_head [2];
    cursor_t b_tail [2], b_head [2], r_tail [2], r_head [2];
    logic [63:0] write_address [2][DEPTH];
    logic [7:0] write_length [2][DEPTH];
    logic [7:0] write_offset [2];
    logic [255:0] pending_data [2][DEPTH];
    logic [31:0] pending_mask [2][DEPTH];
    logic pending_last [2][DEPTH];
    logic [255:0] returned_data [2][DEPTH];
    logic return_last [2][DEPTH];
    int b_due [2][DEPTH];
    int memory_cycle=0;
    int packet_read_extra=0;
    initial begin
        if ($value$plusargs("packet_read_extra=%d", packet_read_extra) && packet_read_extra < 0)
            $fatal(1,"Negative packet read delay");
    end

    logic read_busy [2], new_read [2], seen_read [2];
    logic [63:0] read_address [2], current_read_address [2];
    int read_length [2], read_remaining [2], read_due [2];
    cursor_t frame_ar_tail, frame_ar_issue, frame_ar_retired;
    logic [63:0] frame_read_address [DEPTH];
    int frame_read_length [DEPTH], frame_read_due [DEPTH];
    logic [3:0] eligible;
    logic [1:0] next_service;

    function automatic bit in_range(input int port, input logic [63:0] address, input int bytes);
        logic [63:0] base;
        int capacity;
        base = port == 0 ? PACKET_BASE : FRAME_BASE;
        capacity = port == 0 ? PACKET_BYTES : FRAME_BYTES;
        return address >= base && address + 64'(bytes) <= base + 64'(capacity) && address[4:0] == 0 &&
               int'(address[11:0])+bytes <= 4096;
    endfunction

    function automatic int memory_index(input int port, input logic [63:0] address);
        if (port == 0) return 32'((address-PACKET_BASE)>>5);
        return PACKET_BYTES/32 + 32'((address-FRAME_BASE)>>5);
    endfunction

    function automatic bit credit(input cursor_t tail, head);
        return (tail-head) != cursor_t'(DEPTH);
    endfunction

    for (genvar port=0; port<2; port++) begin : clients
        localparam bit PIPELINED_READ = port == 1 && FRAME_READ_CREDITS > 1;
        assign arready[port] = !reset && (PIPELINED_READ ?
            (frame_ar_tail-frame_ar_retired) != cursor_t'(FRAME_READ_CREDITS) : !read_busy[port]);
        assign rvalid[port] = !reset && r_tail[port] != r_head[port];
        assign rdata[port] = returned_data[port][r_head[port][3:0]];
        assign rlast[port] = return_last[port][r_head[port][3:0]];
        assign awready[port] = !reset && credit(aw_tail[port],aw_head[port]);
        assign wready[port] = !reset && credit(w_tail[port],w_head[port]);
        assign bvalid[port] = !reset && b_tail[port] != b_head[port] &&
                               memory_cycle >= b_due[port][b_head[port][3:0]];
        assign eligible[2*port+RD] = read_remaining[port] != 0 && memory_cycle >= read_due[port] &&
                                     credit(r_tail[port],r_head[port]) && memory_cycle % 11 != 0;
        assign eligible[2*port+WR] = aw_head[port] != aw_tail[port] && w_head[port] != w_tail[port] &&
                                     credit(b_tail[port],b_head[port]);

        always @(posedge client_clk[port]) begin
            if (reset) begin
                read_busy[port] <= 0;
                new_read[port] <= 0;
                if (PIPELINED_READ) begin
                    frame_ar_tail <= 0;
                    frame_ar_retired <= 0;
                end
                r_head[port] <= 0;
                aw_tail[port] <= 0;
                w_tail[port] <= 0;
                b_head[port] <= 0;
            end else begin
                if (arvalid[port] && arready[port]) begin
                    if (!in_range(port,araddr[port],32*(int'(arlen[port])+1)))
                        $fatal(1,"client %0d invalid DDR AR %h",port,araddr[port]);
                    if (PIPELINED_READ) begin
                        frame_read_address[frame_ar_tail[3:0]] <= araddr[port];
                        frame_read_length[frame_ar_tail[3:0]] <= int'(arlen[port])+1;
                        frame_read_due[frame_ar_tail[3:0]] <= memory_cycle+1+READ_LATENCY;
                        frame_ar_tail <= frame_ar_tail+1;
                    end else begin
                        read_busy[port] <= 1;
                        read_address[port] <= araddr[port];
                        read_length[port] <= int'(arlen[port])+1;
                        new_read[port] <= !new_read[port];
                    end
                end
                if (rvalid[port] && rready[port]) begin
                    r_head[port] <= r_head[port]+1;
                    if (rlast[port]) begin
                        if (PIPELINED_READ) frame_ar_retired <= frame_ar_retired+1;
                        else read_busy[port] <= 0;
                    end
                end
                if (awvalid[port] && awready[port]) begin
                    if (!in_range(port,awaddr[port],32*(int'(awlen[port])+1)) ||
                        (int'(awlen[port])+1 > (port == 1 ? FRAME_WRITE_BURST_BEATS :
                            (awaddr[port] < PACKET_BASE+8*1024*1024 ? INPUT_WRITE_BURST_BEATS : 1))))
                        $fatal(1,"client %0d invalid DDR AW %h len=%0d",port,awaddr[port],awlen[port]);
                    write_address[port][aw_tail[port][3:0]] <= awaddr[port];
                    write_length[port][aw_tail[port][3:0]] <= awlen[port];
                    aw_tail[port] <= aw_tail[port]+1;
                end
                if (wvalid[port] && wready[port]) begin
                    if (wstrb[port] == 0) $fatal(1,"invalid DDR W");
                    pending_data[port][w_tail[port][3:0]] <= wdata[port];
                    pending_mask[port][w_tail[port][3:0]] <= wstrb[port];
                    pending_last[port][w_tail[port][3:0]] <= wlast[port];
                    w_tail[port] <= w_tail[port]+1;
                end
                if (bvalid[port] && bready[port]) b_head[port] <= b_head[port]+1;
            end
        end
    end

    always @(posedge memory_clk) begin : arbiter
        int chosen, candidate, port, index;
        logic [255:0] merged_word;
        if (reset) begin
            memory_cycle <= 0;
            reserved_slots <= 0;
            contested_slots <= 0;
            mixed_client_slots <= 0;
            packet_read_beats <= 0;
            packet_write_beats <= 0;
            frame_read_beats <= 0;
            frame_write_beats <= 0;
            next_service <= 0;
            frame_ar_issue <= 0;
            for (int i=0; i<2; i++) begin
                seen_read[i] <= 0;
                read_remaining[i] <= 0;
                r_tail[i] <= 0;
                aw_head[i] <= 0;
                write_offset[i] <= 0;
                w_head[i] <= 0;
                b_tail[i] <= 0;
            end
        end else begin
            memory_cycle <= memory_cycle+1;
            for (int i=0; i<2; i++) begin
                if (i == 1 && FRAME_READ_CREDITS > 1) begin
                    if (read_remaining[i] == 0 && frame_ar_issue != frame_ar_tail) begin
                        current_read_address[i] <= frame_read_address[frame_ar_issue[3:0]];
                        read_remaining[i] <= frame_read_length[frame_ar_issue[3:0]];
                        read_due[i] <= frame_read_due[frame_ar_issue[3:0]];
                        frame_ar_issue <= frame_ar_issue+1;
                    end
                end else if (seen_read[i] != new_read[i]) begin
                    if (read_remaining[i] != 0) $fatal(1,"multiple outstanding DDR read bursts");
                    seen_read[i] <= new_read[i];
                    current_read_address[i] <= read_address[i];
                    read_remaining[i] <= read_length[i];
                    read_due[i] <= memory_cycle+READ_LATENCY +
                        ((i == 0 && read_address[i] < PACKET_BASE+8*1024*1024) ? packet_read_extra : 0);
                end
            end
            chosen = -1;
            if (memory_cycle % RESERVATION_PERIOD >= RESERVATION) begin
                for (int step=0; step<4; step++) begin
                    candidate = (int'(next_service)+step) & 3;
                    if (chosen == -1 && eligible[candidate]) chosen = candidate;
                end
            end else if (eligible != 0) reserved_slots <= reserved_slots+1;

            if (chosen >= 0) begin
                if ($countones(eligible) > 1) contested_slots <= contested_slots+1;
                if (|eligible[1:0] && |eligible[3:2]) mixed_client_slots <= mixed_client_slots+1;
                port = chosen >> 1;
                next_service <= 2'(chosen+1);
                if ((chosen & 1) == RD) begin
                    index = memory_index(port,current_read_address[port]);
                    returned_data[port][r_tail[port][3:0]] <= memory[index];
                    return_last[port][r_tail[port][3:0]] <= read_remaining[port] == 1;
                    r_tail[port] <= r_tail[port]+1;
                    read_remaining[port] <= read_remaining[port]-1;
                    current_read_address[port] <= current_read_address[port]+32;
                    if (port == 0) packet_read_beats <= packet_read_beats+1;
                    else frame_read_beats <= frame_read_beats+1;
                end else begin
                    index = memory_index(port,write_address[port][aw_head[port][3:0]]) + int'(write_offset[port]);
                    if (pending_last[port][w_head[port][3:0]] !==
                        (write_offset[port] == write_length[port][aw_head[port][3:0]]))
                        $fatal(1,"client %0d WLAST disagrees with accepted AWLEN",port);
                    merged_word = memory[index];
                    for (int lane=0; lane<32; lane++)
                        if (pending_mask[port][w_head[port][3:0]][lane])
                            merged_word[8*lane+:8] = pending_data[port][w_head[port][3:0]][8*lane+:8];
                    memory[index] <= merged_word;
                    w_head[port] <= w_head[port]+1;
                    if (pending_last[port][w_head[port][3:0]]) begin
                        aw_head[port] <= aw_head[port]+1;
                        write_offset[port] <= 0;
                        b_due[port][b_tail[port][3:0]] <= memory_cycle+RESPONSE_LATENCY;
                        b_tail[port] <= b_tail[port]+1;
                    end else write_offset[port] <= write_offset[port]+1;
                    if (port == 0) packet_write_beats <= packet_write_beats+1;
                    else frame_write_beats <= frame_write_beats+1;
                end
            end
        end
    end
endmodule
