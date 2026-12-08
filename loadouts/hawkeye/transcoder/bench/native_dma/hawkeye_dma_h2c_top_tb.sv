`timescale 1ns/1ps
module hawkeye_dma_h2c_top_tb;
    import hawkeye_mem_pkg::*;
    logic core_clk = 0, bank_a_clk = 0, bank_b_clk = 0;
    wire [1:0] memory_clk = {bank_b_clk, bank_a_clk};
    always #2 core_clk = !core_clk;
    always #2.5 bank_a_clk = !bank_a_clk;
    always #2.75 bank_b_clk = !bank_b_clk;
    logic reset_n = 0, link_up = 1, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h0200;
    logic [11:0] bar_address = 0;
    logic bar_write = 0, bar_selected, dma_busy;
    logic [31:0] bar_writedata = 0, bar_readdata;
    logic reserve_valid, reserve_bank, reserve_slot, reserve_ready = 0;
    logic release_valid, release_ok, release_ready = 0;
    logic [31:0] release_length;
    logic read_valid, read_issue = 0;
    logic [255:0] read_tlp, rx_tlp = 0;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    wire mem_request_t bank_request [2];
    wire mem_response_t bank_response [2];
    wire [1:0] bank_exact, bank_dirty;

    hawkeye_dma_h2c_top #(.DUAL_SLOT(1'b1), .RESERVE_TIMEOUT(48)) dut (.*);
    for (genvar index = 0; index < 2; index++) begin : banks
        hawkeye_dma_h2c_bank_model #(.BANK(index)) memory (
            .clk(memory_clk[index]), .reset_n, .request(bank_request[index]),
            .response(bank_response[index]), .exact(bank_exact[index]), .dirty(bank_dirty[index])
        );
    end

    task automatic write_word(input logic [11:0] address, input logic [31:0] value);
        @(negedge core_clk);
        bar_address = address;
        bar_write = 1;
        bar_writedata = value;
        @(negedge core_clk);
        bar_write = 0;
    endtask

    task automatic expect_word(input logic [11:0] address, input logic selected,
                               input logic [31:0] value);
        bar_address = address;
        #1;
        if (bar_selected != selected || bar_readdata != value)
            $fatal(1, "BAR %03x wrong, wanted %08x got %08x", address, value, bar_readdata);
    endtask

    task automatic configure(input logic [31:0] target);
        write_word(12'h410, 32'h00002000);
        write_word(12'h418, 32'h00000001);
        write_word(12'h420, 128);
        write_word(12'h428, 101);
        write_word(12'h430, target);
        write_word(12'h438, 1);
    endtask

    task automatic complete_tlp(input logic [7:0] tag);
        int n, lanes;
        wait (read_valid);
        @(negedge core_clk);
        if (read_tlp[31:0] != 32'h20000020 || read_tlp[63:32] != {requester_id, 8'h1e, 8'hff} ||
            {read_tlp[95:64], read_tlp[127:96]} != 64'h100002000)
            $fatal(1, "bad H2C request after mailbox command");
        read_issue = 1;
        @(negedge core_clk);
        read_issue = 0;
        repeat (150) @(negedge core_clk);
        rx_valid = 1;
        rx_sop = 1;
        rx_tlp = 0;
        rx_tlp[31:0] = 32'h4a000020;
        rx_tlp[63:32] = 32'd128;
        rx_tlp[95:64] = {requester_id, tag, 8'd0};
        for (int i = 0; i < 16; i++)
            rx_tlp[128+8*i +: 8] = 8'(i ^ 8'h5a);
        n = 16;
        while (n < 128) begin
            @(negedge core_clk);
            rx_tlp = 0;
            rx_sop = 0;
            lanes = 128 - n < 32 ? 128 - n : 32;
            for (int i = 0; i < lanes; i++)
                rx_tlp[8*i +: 8] = 8'((n + i) ^ 8'h5a);
            n += lanes;
            rx_eop = n == 128;
        end
        @(negedge core_clk);
        rx_valid = 0;
        rx_eop = 0;
    endtask

    initial begin
        repeat (5) @(negedge core_clk);
        reset_n = 1;
        repeat (5) @(negedge core_clk);
        expect_word(12'h148, 0, 0);
        expect_word(12'h800, 0, 0);
        expect_word(12'h400, 1, 32'h48444331);
        expect_word(12'h408, 1, 1);
        expect_word(12'h440, 1, 0);
        configure(32'd4);
        expect_word(12'h440, 1, 32'h00000606);
        if (reserve_valid || read_valid) $fatal(1, "invalid target acquired a reservation");
        write_word(12'h450, 1);
        configure(32'd3);
        if (!reserve_valid || !reserve_bank || !reserve_slot || !dma_busy)
            $fatal(1, "mailbox did not request the selected bank and slot");
        repeat (51) @(negedge core_clk);
        expect_word(12'h440, 1, 32'h00000706);
        if (read_valid || bank_dirty != 0) $fatal(1, "denied slot touched PCIe or DDR");
        write_word(12'h450, 1);

        configure(32'd3);
        @(negedge core_clk);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        expect_word(12'h440, 1, 1);
        write_word(12'h428, 8);
        expect_word(12'h428, 1, 101);
        complete_tlp(8'h1e);
        wait (release_valid);
        if (!release_ok || release_length != 101 || bank_exact != 2'b10 || bank_dirty != 2'b10)
            $fatal(1, "release preceded exact fenced commit in the right bank");
        repeat (8) begin
            @(negedge core_clk);
            expect_word(12'h440, 1, 1);
            if (!release_valid) $fatal(1, "release lost under backpressure");
        end
        release_ready = 1;
        @(negedge core_clk);
        release_ready = 0;
        expect_word(12'h440, 1, 2);
        expect_word(12'h448, 1, 101);
        write_word(12'h450, 1);
        expect_word(12'h440, 1, 0);

        configure(0);
        @(negedge core_clk);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        complete_tlp(8'h1f);
        expect_word(12'h440, 1, 32'h0000030f);
        expect_word(12'h448, 1, 0);
        write_word(12'h450, 1);
        expect_word(12'h440, 1, 32'h0000030f);
        if (release_valid || read_valid || bank_dirty[0])
            $fatal(1, "quarantine released ownership or touched the wrong bank");
        $display("HAWKEYE_H2C_BAR_CDC_PASS ABI, grant timeout, guarded Bank B slot 1, distinct clocks, fenced 101 bytes, quarantine");
        $finish;
    end
    initial begin
        #20000;
        $fatal(1, "H2C BAR watchdog");
    end
endmodule

module hawkeye_dma_h2c_bank_model #(parameter bit BANK = 0) (
    input logic clk, reset_n,
    input hawkeye_mem_pkg::mem_request_t request,
    output hawkeye_mem_pkg::mem_response_t response,
    output logic exact, dirty
);
    localparam int WIDTH = BANK ? 512 : 256;
    localparam int SHIFT = BANK ? 6 : 5;
    localparam logic [63:0] BASE = BANK ? 64'h40000000 : 64'd0;
    localparam int INDEX = BANK ? 24'h10000 : 0;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid;
    logic [24:0] amm_address;
    logic [6:0] amm_burstcount;
    logic [WIDTH-1:0] amm_writedata, amm_readdata;
    logic [WIDTH/8-1:0] amm_byteenable;
    logic [WIDTH-1:0] contents [0:3], data_pipeline [0:59];
    logic [59:0] valid_pipeline = 0;
    int cycles = 0;
    wire [24:0] word_index = amm_address - 25'(INDEX);
    assign amm_ready = cycles % 7 != 0;
    assign amm_readdatavalid = valid_pipeline[59];
    assign amm_readdata = data_pipeline[59];

    hawkeye_emif_batch #(.MEM_WIDTH(WIDTH), .MEM_ADDR_WIDTH(25), .BANK_BASE(BASE), .RANGE_BASE(BASE),
                         .RANGE_SIZE(64'h800000), .DEPTH(4), .READ_WINDOW(2),
                         .INTERLEAVE_READS(1'b1)) bridge (
        .clk, .reset_n, .calibrated(1'b1), .idle(),
        .awvalid(request.awvalid), .awready(response.awready), .awaddr(request.awaddr), .awid(request.awid),
        .wvalid(request.wvalid), .wready(response.wready), .wdata(request.wdata), .wstrb(request.wstrb),
        .bvalid(response.bvalid), .bready(request.bready), .bresp(response.bresp), .bid(response.bid),
        .arvalid(request.arvalid), .arready(response.arready), .araddr(request.araddr),
        .arlen(request.arlen), .arid(request.arid),
        .rvalid(response.rvalid), .rready(request.rready), .rlast(response.rlast), .rresp(response.rresp),
        .rid(response.rid), .rdata(response.rdata),
        .amm_read, .amm_write, .amm_ready, .amm_address, .amm_burstcount, .amm_writedata, .amm_byteenable,
        .amm_readdatavalid, .amm_readdata
    );

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!reset_n) begin
            valid_pipeline <= 0;
            dirty <= 0;
            for (int i = 0; i < 4; i++)
                contents[i] <= {(WIDTH/8){8'ha5}};
        end else begin
            valid_pipeline <= {valid_pipeline[58:0], amm_ready && amm_read};
            for (int i = 1; i < 60; i++)
                data_pipeline[i] <= data_pipeline[i-1];
            if ((amm_read || amm_write) && amm_ready && (word_index >= 4 || amm_burstcount != 1))
                $fatal(1, "unexpected Bank %0d command", BANK);
            if (amm_read && amm_ready)
                data_pipeline[0] <= contents[word_index];
            if (amm_write && amm_ready) begin
                dirty <= 1;
                for (int i = 0; i < WIDTH / 8; i++) begin
                    if (amm_byteenable[i])
                        contents[word_index][8*i +: 8] <= amm_writedata[8*i +: 8];
                end
            end
        end
    end

    always_comb begin
        exact = dirty;
        for (int i = 0; i < 128; i++) begin
            if (contents[i >> SHIFT][8*(i % (WIDTH/8)) +: 8] != (i < 101 ? 8'(i ^ 8'h5a) : 8'ha5))
                exact = 0;
        end
    end
endmodule
