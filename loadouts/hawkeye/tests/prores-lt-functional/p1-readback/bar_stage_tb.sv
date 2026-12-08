`timescale 1ns/1ps
module bar_stage_tb;
    logic clk = 0, reset = 1, link_up = 0, bus_master = 1, config_valid = 1;
    logic rx_valid = 0;
    logic [255:0] rx_data = '0;
    wire tx_valid, tx_sop, tx_eop, mailbox_write;
    wire [1:0] tx_empty;
    wire [255:0] tx_data;
    wire [11:0] mailbox_address;
    wire [31:0] mailbox_writedata;
    logic [31:0] mailbox_word = '0;
    wire [31:0] mailbox_readdata = mailbox_address == 12'h408 ? mailbox_word : 0;
    int writes = 0, completions = 0;
    always #5 clk = !clk;

    hawkeye_native_dma_mailbox dut (
        .clk, .reset, .link_up, .bus_master, .config_valid, .requester_id(16'h1410),
        .rx_valid, .rx_sop(1'b1), .rx_eop(1'b1), .rx_error(1'b0), .rx_bar(8'h01), .rx_data,
        .tx_ready(1'b1), .tx_valid, .tx_data_start(), .tx_sop, .tx_eop, .tx_empty, .tx_data,
        .mailbox_address, .mailbox_write, .mailbox_writedata, .mailbox_readdata,
        .legacy_dma_idle(), .block_legacy_dma(1'b0)
    );

    task automatic bar(input bit write_op, input logic [11:0] address,
                       input logic [7:0] tag, input logic [31:0] data);
        rx_data = {96'd0, data, 32'd0, 32'(address), 16'h8400, tag, 8'h0f,
                   write_op ? 32'h40000001 : 32'h00000001};
        rx_valid = 1;
        @(negedge clk);
        rx_valid = 0;
    endtask

    always @(posedge clk) begin
        if (mailbox_write) begin
            if (!link_up || reset || !config_valid || mailbox_address != 12'h408) $fatal(1, "unexpected BAR write");
            mailbox_word <= mailbox_writedata;
            writes++;
        end
        if (tx_valid) begin
            if (!link_up || reset || tx_data[31:0] != 32'h4a000001 || !tx_sop || !tx_eop || tx_empty != 1)
                $fatal(1, "unexpected or unqualified BAR completion");
            case (completions)
                0: if (tx_data[79:72] != 8'h45 || tx_data[70:64] != 7'h08 || tx_data[159:128] != 32'h5aabc123)
                    $fatal(1, "ordered mailbox read differs: tag=%h address=%h data=%h writes=%0d",
                           tx_data[79:72], tx_data[70:64], tx_data[159:128], writes);
                1: if (tx_data[79:72] != 8'h46 || tx_data[70:64] != 7'h00 || tx_data[159:128] != 32'h48454e44)
                    $fatal(1, "legacy BAR read data or request metadata differs");
                2: if (tx_data[79:72] != 8'h47 || tx_data[70:64] != 7'h08 || tx_data[159:128] != 32'h5aabc123)
                    $fatal(1, "BAR state changed during the link or configuration stop");
                default: $fatal(1, "extra BAR completion");
            endcase
            completions++;
        end
    end

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        link_up = 1;
        bar(1, 12'h408, 8'h44, 32'h5aabc123);
        bar(0, 12'h408, 8'h45, 0);
        repeat (8) @(negedge clk);
        bar(0, 12'h000, 8'h46, 0);
        repeat (8) @(negedge clk);
        bar(1, 12'h408, 8'h00, 32'hbad1);
        @(negedge clk); // The write was decoded and has not retired.
        link_up = 0;
        repeat (3) @(negedge clk);
        link_up = 1;
        bar(1, 12'h408, 8'h00, 32'hbad2);
        @(negedge clk);
        config_valid = 0;
        repeat (3) @(negedge clk);
        config_valid = 1;
        bar(0, 12'h408, 8'h47, 0);
        repeat (8) @(negedge clk);
        if (writes != 1 || completions != 3) $fatal(1, "BAR command coverage incomplete");
        $display("P1_BAR_STAGE_PASS writes=%0d completions=%0d link_and_config_drops=2", writes, completions);
        $finish;
    end
endmodule
