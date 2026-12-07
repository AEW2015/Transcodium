// SPDX-License-Identifier: 0BSD
// Exercise the archived bridge and board I/O with a synchronous 245 FIFO peer.
module phy_tb;
    timeunit 1ns;
    timeprecision 1ps;
    logic clk = 0;
    always #7.5 clk = !clk;

    logic reset_n = 0;
    logic [31:0] stimulus [0:7];
    int offered = 0, consumed = 0, replies = 0, cycles = 0;
    wire rxf_n = offered == consumed;
    wire txe_n = cycles % 7 < 3;
    wire oe_n, rd_n, wr_n, chip_reset_n, siwu_n;
    tri [31:0] data;
    tri [3:0] be;
    assign data = !oe_n && !rxf_n ? stimulus[consumed] : 32'bz;
    assign be = !oe_n && !rxf_n ? 4'hf : 4'bz;

    avant_transcodium #(.WITH_CODEC(0)) dut (
        .reset_n(reset_n), .ft601_clk(clk), .ft601_rxf_n(rxf_n), .ft601_txe_n(txe_n),
        .ft601_data(data), .ft601_be(be), .ft601_oe_n(oe_n), .ft601_rd_n(rd_n),
        .ft601_wr_n(wr_n), .ft601_siwu_n(siwu_n), .ft601_reset_n(chip_reset_n)
    );

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!oe_n && !wr_n) $fatal(1, "read and write directions overlap");
        if (!rd_n && !rxf_n) begin
            if (oe_n) $fatal(1, "read before enabling the FT601 output");
            consumed <= consumed + 1;
        end
        if (!wr_n && !txe_n) begin
            if (be !== 4'hf || data !== stimulus[2 * replies + 1])
                $fatal(1, "echo payload or byte lanes differ at reply %0d", replies);
            replies <= replies + 1;
        end
        if (cycles == 300) $fatal(1, "FIFO transaction timed out");
    end

    initial begin
        stimulus[0] = 32'h4f484345;
        stimulus[1] = 32'h01234567;
        stimulus[2] = 32'h4f484345;
        stimulus[3] = 32'h89abcdef;
        stimulus[4] = 32'h4f484345;
        stimulus[5] = 32'h00000000;
        stimulus[6] = 32'h4f484345;
        stimulus[7] = 32'hffffffff;
        repeat (3) @(negedge clk);
        reset_n = 1;
        repeat (5) @(negedge clk);
        if (!chip_reset_n || !siwu_n) $fatal(1, "invalid FT601 idle pin state");
        for (int i = 0; i < 4; i++) begin
            offered = 2 * i + 1;
            wait (consumed == offered);
            repeat (2) @(negedge clk);
            offered = 2 * i + 2;
            wait (replies == i + 1);
            @(negedge clk);
        end
        if (consumed != 8) $fatal(1, "incomplete echo requests");
        $display("Four FT601 pin-level echoes matched under FIFO stalls");
        $finish;
    end
endmodule
