`timescale 1ns/1ps
// One in-place LAST picture. Four SP512Ks store even blocks, thirty
// 512x128 EBR banks store odd blocks. Never reset the contents between frames.
module last_pairs(
    input logic [14:0] released,
    input logic req_valid,
    output logic req_ready,
    input logic [9:0] req_pair,
    input logic clk, frame_reset, key, small_frame,
    input logic rd_ready, wr_valid,
    input logic [127:0] wr_data,
    output logic [127:0] rd_data,
    output logic rd_valid, wr_ready, drained
);
    wire [14:0] words = small_frame ? 15'd16320 : 15'd30464;
    logic [14:0] issued,consumed,written;
    logic [13:0] ra,wa;
    logic [4:0] rb,wb;
    logic rbank,wbank;
    logic [2:0] outstanding,queued;
    logic [1:0] head,tail;
    logic [127:0] fifo [0:3];
    assign rd_valid = queued != 0 && !frame_reset;
    assign rd_data = fifo[head];
    // A paired fetch starts at beat 17 * pair in both physical banks.
    // Completion of that pair precedes the next request. Writes retain C's
    // sequential Morton order, gated by complete predictor delivery.
    logic [5:0] remaining;
    assign req_ready = !frame_reset && !key && remaining == 0 && outstanding == 0 && issued < words;
    assign wr_ready = !frame_reset && written < words && (key || written < released);
    wire take = rd_ready && rd_valid;
    wire put = wr_ready && wr_valid;
    wire fetch = !frame_reset && !key && remaining != 0 && (outstanding < 4 || take) &&
                 !(put && rbank == wbank);
    // Registered commands absorb the core write mux and keep bank fanout
    // out of the handshake. A stalled read reserves its place in the FIFO.
    logic put_q,fetch_q,odd_rd,odd_wr,valid1,valid2;
    logic [13:0] la,ea;
    logic [127:0] din;
    always_ff @(posedge clk) begin
        la <= put && !wbank ? wa : ra;
        ea <= put && wbank ? wa : ra;
        odd_rd <= rbank;
        odd_wr <= wbank;
        din <= wr_data;
        if (frame_reset) begin
            put_q <= 0; fetch_q <= 0; valid1 <= 0; valid2 <= 0;
        end else begin
            put_q <= put; fetch_q <= fetch; valid1 <= fetch_q; valid2 <= valid1;
        end
    end
    assign drained = written == words && !put_q && (key || consumed == words);
    always_ff @(posedge clk) begin
        if (frame_reset) begin
            remaining <= 0;
            issued <= 0; consumed <= 0; written <= 0;
            ra <= 0; wa <= 0; rb <= 0; wb <= 0; rbank <= 0; wbank <= 0;
            outstanding <= 0; queued <= 0; head <= 0; tail <= 0;
        end else begin
            outstanding <= outstanding + 3'(fetch) - 3'(take);
            queued <= queued + 3'(valid2) - 3'(take);
            if (take) begin consumed <= consumed + 1'b1; head <= head + 1'b1; end
            if (valid2) tail <= tail + 1'b1;
            if (req_ready && req_valid) begin
                ra <= {req_pair,4'b0} + 14'(req_pair);
                remaining <= 34;
            end
            if (fetch) begin
                remaining <= remaining - 1'b1;
                issued <= issued + 1'b1;
                if (rb==16) begin
                    rb <= 0; rbank <= ~rbank;
                    ra <= rbank ? ra+1'b1 : ra-14'd16;
                end else begin rb <= rb+1'b1; ra <= ra+1'b1; end
            end
            if (put) begin
                written <= written + 1'b1;
                if (wb==16) begin
                    wb <= 0; wbank <= ~wbank;
                    wa <= wbank ? wa+1'b1 : wa-14'd16;
                end else begin wb <= wb+1'b1; wa <= wa+1'b1; end
            end
`ifdef VERILATOR
            if (req_ready && req_valid && (rbank || rb != 0 || req_pair >= (small_frame ? 480 : 896)))
                $fatal(1,"bad pair request");
            if (put && !key && written >= consumed) $fatal(1,"overwrote unread LAST");
            if (put && wa >= 15232) $fatal(1,"LAST write overflow");
            if (fetch && ra >= 15232) $fatal(1,"LAST read overflow");
            if (outstanding>4 || queued>outstanding) $fatal(1,"LAST credit error");
`endif
        end
    end
    wire le = put_q && !odd_wr;
    wire [127:0] lq;
    for (genvar k=0;k<4;k++) begin : lram_group
        SP512K #(.OUTREG("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) ram (
            .CLK(clk), .AD(la), .CS(1'b1), .CE(le || (fetch_q && !odd_rd)), .WE(le),
            .DI(din[k*32+:32]), .DO(lq[k*32+:32]), .BYTEEN_N(4'b0),
            .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB());
    end
    logic [127:0] eq [0:31];
    assign eq[30]=0; assign eq[31]=0;
    for (genvar k=0;k<30;k++) begin : embedded
        wire enable = ea[13:9] == 5'(k);
        for (genvar part=0;part<4;part++) begin : slices
            (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] mem [0:511];
            always_ff @(posedge clk) begin
                if (put_q && odd_wr && enable) mem[ea[8:0]] <= din[32*part+:32];
                if (fetch_q && odd_rd && enable) eq[k][32*part+:32] <= mem[ea[8:0]];
            end
        end
    end
    // Split the bank selection over two cycles. There are four reserved
    // credits covering command, synchronous RAM, grouped mux and output.
    logic [4:0] bank1;
    logic [2:0] group2;
    logic odd1;
    logic [127:0] group_data [0:4];
    always_ff @(posedge clk) begin
        bank1 <= ea[13:9]; odd1 <= odd_rd;
        group2 <= odd1 ? {1'b0,bank1[4:3]} : 3'd4;
        group_data[4] <= lq;
        for (int j=0;j<4;j++)
            group_data[j] <= eq[j*8+int'(bank1[2:0])];
        if (valid2) fifo[tail] <= group_data[group2];
    end
endmodule
