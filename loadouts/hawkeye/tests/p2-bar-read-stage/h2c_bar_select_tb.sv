`timescale 1ns/1ps

module p2_h2c_bar_endpoint #(
    parameter bit PREDECODED = 0
) (
    input logic clk, reset, link_up, config_valid, tx_ready, rx_valid,
    input logic [255:0] rx_data,
    output wire tx_valid, tx_sop, tx_eop, post_write,
    output wire [1:0] tx_empty,
    output wire [255:0] tx_data,
    output wire [11:0] write_address, read_address,
    output wire [31:0] write_data, h2c_read_data,
    output wire h2c_select
);
    wire read_h2c;
    // Retain distinct responses for C2H and PIO on the unchanged parts of the mux.
    wire c2h_select = read_address[11:7] == 5'h09;
    wire [31:0] c2h_response = {16'hc201, 4'd0, read_address};
    wire [31:0] pio_response = {16'h8101, 4'd0, read_address};
    wire [31:0] read_data = h2c_select ? h2c_read_data : c2h_select ? c2h_response : pio_response;

    if (PREDECODED) begin : edited
        hawkeye_native_dma_mailbox_predecoded app (
            .clk, .reset, .link_up, .config_valid, .bus_master(1'b1), .requester_id(16'hf812),
            .rx_valid, .rx_sop(1'b1), .rx_eop(1'b1), .rx_error(1'b0), .rx_bar(8'h01), .rx_data,
            .tx_ready, .tx_valid, .tx_data_start(), .tx_data, .tx_empty, .tx_sop, .tx_eop,
            .mailbox_address(write_address), .mailbox_read_address(read_address), .mailbox_read_h2c(read_h2c),
            .mailbox_write(post_write), .mailbox_writedata(write_data), .mailbox_readdata(read_data),
            .legacy_dma_idle(), .block_legacy_dma(1'b0)
        );
        hawkeye_dma_h2c_bar_predecoded bar (
            .clk, .reset_n(!reset), .bar_address(write_address), .bar_read_address(read_address), .bar_read_h2c(read_h2c),
            .bar_write(post_write), .bar_writedata(write_data), .bar_readdata(h2c_read_data), .bar_selected(h2c_select),
            .dma_busy(), .reserve_valid(), .reserve_bank(), .reserve_slot(), .reserve_ready(1'b0),
            .release_valid(), .release_ok(), .release_ready(1'b0), .release_length(), .cmd_valid(), .slot_granted(),
            .cmd_bank(), .cmd_slot(), .cmd_ready(1'b0), .cmd_host_base(), .cmd_host_span(), .cmd_length(),
            .done_valid(1'b0), .quarantine(1'b0), .done_ready(), .status(3'd0)
        );
    end else begin : original
        hawkeye_native_dma_mailbox app (
            .clk, .reset, .link_up, .config_valid, .bus_master(1'b1), .requester_id(16'hf812),
            .rx_valid, .rx_sop(1'b1), .rx_eop(1'b1), .rx_error(1'b0), .rx_bar(8'h01), .rx_data,
            .tx_ready, .tx_valid, .tx_data_start(), .tx_data, .tx_empty, .tx_sop, .tx_eop,
            .mailbox_address(write_address), .mailbox_read_address(read_address),
            .mailbox_write(post_write), .mailbox_writedata(write_data), .mailbox_readdata(read_data),
            .legacy_dma_idle(), .block_legacy_dma(1'b0)
        );
        hawkeye_dma_h2c_bar bar (
            .clk, .reset_n(!reset), .bar_address(write_address), .bar_read_address(read_address),
            .bar_write(post_write), .bar_writedata(write_data), .bar_readdata(h2c_read_data), .bar_selected(h2c_select),
            .dma_busy(), .reserve_valid(), .reserve_bank(), .reserve_slot(), .reserve_ready(1'b0),
            .release_valid(), .release_ok(), .release_ready(1'b0), .release_length(), .cmd_valid(), .slot_granted(),
            .cmd_bank(), .cmd_slot(), .cmd_ready(1'b0), .cmd_host_base(), .cmd_host_span(), .cmd_length(),
            .done_valid(1'b0), .quarantine(1'b0), .done_ready(), .status(3'd0)
        );
    end
endmodule

module p2_h2c_bar_select_tb;
    logic clk = 0, reset = 1, link_up = 0, config_valid = 1, tx_ready = 1, rx_valid = 0;
    logic [255:0] rx_data = 0;
    always #2 clk = !clk;
    wire [1:0] tx_valid, tx_sop, tx_eop, post_write, h2c_select;
    wire [1:0] tx_empty [2];
    wire [255:0] tx_data [2];
    wire [11:0] write_address [2], read_address [2];
    wire [31:0] write_data [2], h2c_read_data [2];
    logic [255:0] captured [520];
    int cycles = 0, reads = 0, writes = 0, consumed = 0, wait_cycles = 0;

    for (genvar kind = 0; kind < 2; kind++) begin : endpoints
        p2_h2c_bar_endpoint #(.PREDECODED(kind == 1)) endpoint (
            .clk, .reset, .link_up, .config_valid, .tx_ready, .rx_valid, .rx_data,
            .tx_valid(tx_valid[kind]), .tx_sop(tx_sop[kind]), .tx_eop(tx_eop[kind]),
            .post_write(post_write[kind]), .tx_empty(tx_empty[kind]), .tx_data(tx_data[kind]),
            .write_address(write_address[kind]), .read_address(read_address[kind]),
            .write_data(write_data[kind]), .h2c_select(h2c_select[kind]), .h2c_read_data(h2c_read_data[kind])
        );
    end

    always @(posedge clk) if (!reset) begin
        cycles <= cycles + 1;
        if ({tx_valid[0], post_write[0], h2c_select[0], read_address[0], h2c_read_data[0]} !==
            {tx_valid[1], post_write[1], h2c_select[1], read_address[1], h2c_read_data[1]})
            $fatal(1, "BAR cycle, aperture or live register data differs");
        if (post_write[0]) begin
            if ({write_address[0], write_data[0]} !== {write_address[1], write_data[1]})
                $fatal(1, "posted write address or payload differs");
            writes <= writes + 1;
        end
        if (tx_valid[0]) begin
            if ({tx_sop[0], tx_eop[0], tx_empty[0], tx_data[0]} !== {tx_sop[1], tx_eop[1], tx_empty[1], tx_data[1]})
                $fatal(1, "BAR completion differs at issue or while held");
            if ({tx_sop[0], tx_eop[0], tx_empty[0]} !== 4'b1101)
                $fatal(1, "BAR completion framing changed");
            if (tx_ready) begin
                captured[reads] <= tx_data[0];
                reads <= reads + 1;
            end else wait_cycles <= wait_cycles + 1;
        end
    end

    task automatic offer(input logic [7:0] fmt, input logic [11:0] address,
                         input logic [7:0] tag, input logic [31:0] data = 0);
        @(negedge clk);
        rx_valid = 1;
        rx_data = 0;
        rx_data[31:24] = fmt;
        rx_data[9:0] = 1;
        rx_data[63:32] = {16'h83a0, tag, 8'h0f};
        rx_data[75:64] = fmt[5] ? 12'hfff : address;
        rx_data[107:96] = fmt[5] ? address : 12'hfff;
        if (fmt[6]) rx_data[159:128] = data;
    endtask

    task automatic idle(input int count);
        @(negedge clk);
        rx_valid = 0;
        repeat (count) @(negedge clk);
    endtask

    task automatic expect_read(input logic [11:0] address, input logic [7:0] tag,
                               input logic [31:0] data = 0, input bit check_data = 1);
        if (consumed >= reads || captured[consumed][95:64] !== {16'h83a0, tag, 1'b0, address[6:0]})
            $fatal(1, "missing, reordered or mistagged BAR response for %h", address);
        if (check_data && captured[consumed][159:128] !== data)
            $fatal(1, "BAR address %h expected %h, found %h", address, data, captured[consumed][159:128]);
        consumed++;
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        link_up = 1;
        for (int index = 0; index < 512; index++) begin
            offer(index[0] ? 8'h20 : 8'h00, 12'(index * 8), 8'(index));
            idle(4);
            expect_read(12'(index * 8), 8'(index), 0, 0);
        end

        offer(8'h60, 12'h418, 0, 32'h11223344);
        offer(8'h00, 12'h418, 8'h01);
        idle(4);
        expect_read(12'h418, 8'h01, 32'h11223344);
        offer(8'h20, 12'h418, 8'h02);
        offer(8'h40, 12'h418, 0, 32'h55667788);
        idle(4);
        expect_read(12'h418, 8'h02, 32'h11223344);
        offer(8'h00, 12'h418, 8'h03);
        idle(4);
        expect_read(12'h418, 8'h03, 32'h55667788);

        offer(8'h40, 12'h430, 0, 4);
        offer(8'h60, 12'h438, 0, 1);
        offer(8'h20, 12'h440, 8'h04);
        idle(4);
        expect_read(12'h440, 8'h04, 32'h606);
        offer(8'h00, 12'h440, 8'h05);
        offer(8'h60, 12'h450, 0, 1);
        idle(4);
        expect_read(12'h440, 8'h05, 32'h606);
        offer(8'h20, 12'h440, 8'h06);
        idle(4);
        expect_read(12'h440, 8'h06, 0);

        offer(8'h40, 12'h430, 0, 0);
        offer(8'h60, 12'h418, 0, 32'h12345678);
        idle(3);
        tx_ready = 0;
        offer(8'h20, 12'h418, 8'h07);
        offer(8'h00, 12'h418, 8'h08);
        offer(8'h40, 12'h418, 0, 32'h87654321);
        idle(5);
        tx_ready = 1;
        idle(4);
        expect_read(12'h418, 8'h07, 32'h12345678);
        expect_read(12'h418, 8'h08, 32'h87654321);

        offer(8'h00, 12'h404, 8'h09);
        idle(4);
        if (reads != 520 || consumed != reads || writes != 8 || wait_cycles < 3)
            $fatal(1, "incorrect swept/ordered transaction totals");
        $display("P2_H2C_BAR_SELECT_PASS cycles=%0d sweep=512 dynamic_reads=8 writes=%0d tx_stall_cycles=%0d",
                 cycles, writes, wait_cycles);
        $finish;
    end

    initial begin
        #15000;
        $fatal(1, "P2 BAR select regression timed out");
    end
endmodule
