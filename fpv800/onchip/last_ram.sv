`timescale 1ns/1ps
// One in-place reconstruction. Both sides traverse 17 beats per block.
// Even blocks use LRAM and odd blocks use EBR. No memory port runs at 2x.
// frame_reset only clears the local stream counters. The supervisory FSM
// must request a key on startup, failed frames or geometry changes.
module last_ram (
    input logic clk, frame_reset, key, small_frame,
    input logic rd_ready, wr_valid,
    input logic [127:0] wr_data,
    output logic [127:0] rd_data,
    output logic rd_valid, wr_ready
);
    wire [14:0] words = small_frame ? 15'd16320 : 15'd30464;
    logic [14:0] issued, written;
    logic [13:0] rbase,wbase;
    logic [4:0] rb,wb;
    logic rbank,wbank;
    wire [13:0] ra = rbase + {9'b0,rb};
    wire [13:0] wa = wbase + {9'b0,wb};
    assign wr_ready = !frame_reset && written < words;
    wire put = wr_valid && wr_ready;
    wire take = rd_valid && rd_ready;
    wire fetch = !frame_reset && !key && issued < words && (!rd_valid || rd_ready)
                 && !(put && wbank == rbank);
    // A 17-word block is retired only after all its old samples have been read.
    logic [14:0] consumed;
    always_ff @(posedge clk) begin
        if (frame_reset) begin
            issued <= 0; consumed <= 0; written <= 0; rd_valid <= 0;
            rbase <= 0; wbase <= 0; rb <= 0; wb <= 0; rbank <= 0; wbank <= 0;
        end else begin
            if (take) consumed <= consumed + 1'b1;
            if (fetch || take) rd_valid <= fetch;
            if (fetch) begin
                issued <= issued + 1'b1;
                if (rb==16) begin
                    rb <= 0; rbank <= ~rbank;
                    if (rbank) rbase <= rbase + 14'd17;
                end else rb <= rb + 1'b1;
            end
            if (put) begin
                written <= written + 1'b1;
                if (wb==16) begin
                    wb <= 0; wbank <= ~wbank;
                    if (wbank) wbase <= wbase + 14'd17;
                end else wb <= wb + 1'b1;
            end
`ifdef VERILATOR
            if (put && !key && written >= consumed) $fatal(1,"overwrote unread LAST");
            if (put && (wa >= 15232)) $fatal(1,"write address overflow");
            if (fetch && (ra >= 15232)) $fatal(1,"read address overflow");
`endif
        end
    end
    wire le = put && !wbank, ee = put && wbank;
    wire [13:0] la = le ? wa : ra;
    wire [127:0] lq;
    for (genvar k=0;k<4;k++) begin : lram_group
        SP512K #(.OUTREG("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) ram (
            .CLK(clk), .AD(la), .CS(1'b1), .CE(le || (fetch && !rbank)), .WE(le),
            .DI(wr_data[k*32+:32]), .DO(lq[k*32+:32]), .BYTEEN_N(4'b0),
            .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB());
    end
    // Simple synchronous EBR slices with registered bank index.
    wire [13:0] ea = ee ? wa : ra;
    logic [127:0] eq [0:29];
    for (genvar k=0;k<30;k++) begin : embedded
        (* syn_ramstyle = "block_ram" *) logic [127:0] mem [0:511];
        always_ff @(posedge clk) begin
            if (ee && ea[13:9]==5'(k)) mem[ea[8:0]] <= wr_data;
            if (fetch && rbank && ea[13:9]==5'(k)) eq[k] <= mem[ea[8:0]];
        end
    end
    logic [4:0] bank_q;
    logic odd_q, fresh;
    logic [127:0] saved;
    wire [127:0] result = odd_q ? eq[bank_q] : lq;
    assign rd_data = fresh ? result : saved;
    always_ff @(posedge clk) begin
        fresh <= fetch;
        if (fetch) begin
            bank_q <= ra[13:9]; odd_q <= rbank;
        end
        if (fresh && !rd_ready) saved <= result;
    end
endmodule
