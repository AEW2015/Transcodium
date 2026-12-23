`timescale 1ns/1ps
// Sequential in-place LAST, one reconstruction. Beats 0..16383 live in
// four parallel SP512Ks. Beats 16384..36719 live in 40 512x128 EBR banks.
// The boundary is inside a record, so it is decoded for every beat.
module last_ram(
    input logic clk, frame_reset, key,
    input logic [1:0] geometry,
    input logic rd_ready, wr_valid,
    input logic [127:0] wr_data,
    output logic [127:0] rd_data,
    output logic rd_valid, wr_ready, drained
);
    wire [15:0] words = geometry == 0 ? 16'd16320 : geometry == 1 ? 16'd30464 : 16'd36720;
    logic [15:0] issued, consumed, written;
    logic [2:0] outstanding, queued;
    logic [1:0] head, tail;
    logic [127:0] fifo [0:3];
    assign rd_valid = queued != 0 && !frame_reset;
    assign rd_data = fifo[head];
    assign wr_ready = !frame_reset && written < words;
    wire take = rd_ready && rd_valid;
    wire put = wr_ready && wr_valid;
    wire read_ebr = |issued[15:14];
    wire write_ebr = |written[15:14];
    wire fetch = !frame_reset && !key && issued < words && (outstanding < 4 || take) &&
                 !(put && read_ebr == write_ebr);
    // Both regions prioritize writes. Register address, selector, enable
    // and data together, leaving same-region conflicts off the RAM ports.
    logic put_q, fetch_q, eb_read, eb_write, valid1, valid2;
    logic [13:0] la;
    logic [14:0] ea;
    logic [127:0] din;
    always_ff @(posedge clk) begin
        la <= put && !write_ebr ? written[13:0] : issued[13:0];
        // Subtracting 16384 in [16384,36719] simply drops bit 14.
        ea <= put && write_ebr ? {written[15],written[13:0]} : {issued[15],issued[13:0]};
        eb_read <= read_ebr;
        eb_write <= write_ebr;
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
            issued <= 0; consumed <= 0; written <= 0;
            outstanding <= 0; queued <= 0; head <= 0; tail <= 0;
        end else begin
            outstanding <= outstanding + 3'(fetch) - 3'(take);
            queued <= queued + 3'(valid2) - 3'(take);
            if (take) begin consumed <= consumed + 1'b1; head <= head + 1'b1; end
            if (valid2) tail <= tail + 1'b1;
            if (fetch) issued <= issued + 1'b1;
            if (put) written <= written + 1'b1;
`ifdef VERILATOR
            if (geometry > 2) $fatal(1,"unsupported geometry");
            if (put && !key && written >= consumed) $fatal(1,"overwrote unread LAST");
            if (put_q && fetch_q && eb_write == eb_read) $fatal(1,"region collision");
            if ((put_q && eb_write || fetch_q && eb_read) && ea >= 20336) $fatal(1,"EBR overflow");
            if (outstanding>4 || queued>outstanding) $fatal(1,"LAST credit error");
`endif
        end
    end
    wire le = put_q && !eb_write;
    wire [127:0] lq;
    for (genvar k=0;k<4;k++) begin : lram_group
        SP512K #(.OUTREG("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) ram (
            .CLK(clk), .AD(la), .CS(1'b1), .CE(le || (fetch_q && !eb_read)), .WE(le),
            .DI(din[k*32+:32]), .DO(lq[k*32+:32]), .BYTEEN_N(4'b0),
            .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB());
    end
    logic [127:0] eq [0:39];
    for (genvar k=0;k<40;k++) begin : embedded
        wire enable = ea[14:9] == 6'(k);
        for (genvar part=0;part<4;part++) begin : slices
            (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] mem [0:511];
            always_ff @(posedge clk) begin
                if (put_q && eb_write && enable) mem[ea[8:0]] <= din[32*part+:32];
                if (fetch_q && eb_read && enable) eq[k][32*part+:32] <= mem[ea[8:0]];
            end
        end
    end
    // Four credits cover the registered command, RAM, grouped mux and FIFO.
    logic [5:0] bank1;
    logic [2:0] group2;
    logic eb1;
    logic [127:0] group_data [0:5];
    always_ff @(posedge clk) begin
        bank1 <= ea[14:9]; eb1 <= eb_read;
        group2 <= eb1 ? bank1[5:3] : 3'd5;
        group_data[5] <= lq;
        for (int j=0;j<5;j++)
            group_data[j] <= eq[j*8+int'(bank1[2:0])];
        if (valid2) fifo[tail] <= group_data[group2];
    end
endmodule
