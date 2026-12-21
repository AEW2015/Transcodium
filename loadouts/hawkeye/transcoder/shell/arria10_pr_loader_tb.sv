`timescale 1ns/1ps

module arria10_pr_loader_tb #(parameter bit CROSS_CLOCKS = 0);
    logic clk = 0;
    logic reset_n = 0;
    logic isolated = 0;
    logic load_valid = 0, load_ready;
    logic [31:0] load_persona_id = 0;
    logic load_result_valid, load_result_ready = 0, load_succeeded;
    logic image_start_valid, image_start_ready = 1;
    logic [31:0] image_persona_id;
    logic image_idle = 1, image_abort, image_error = 0;
    logic image_word_valid = 0, image_word_ready;
    logic [31:0] image_word_data = 0;
    logic image_word_last = 0;
    logic pr_nreset, pr_read, pr_write, pr_waitrequest;
    logic [3:0] pr_address;
    logic [31:0] pr_writedata, pr_readdata;
    logic [2:0] last_pr_status, failure_reason;

    localparam logic [31:0] FIRST = 32'h6241100f;
    localparam logic [31:0] LAST = 32'hcc889270;
    logic crc_error = 0, stuck_start = 0;
    logic pr_clk = 0, clock_locked = 1;
    int data_writes, start_writes, stalled_cycles;

    arria10_pr_loader #(.WATCHDOG_CYCLES(CROSS_CLOCKS ? 128 : 13)) dut (.*);
    if (CROSS_CLOCKS) begin : crossed
        wire ip_nreset, ip_read, ip_write, ip_waitrequest;
        wire [3:0] ip_address;
        wire [31:0] ip_writedata, ip_readdata;
        hawkeye_pr_avmm_cdc bridge (
            .source_clk(clk), .pr_clk, .reset_n, .clock_locked, .loader_nreset(pr_nreset),
            .source_address(pr_address), .source_read(pr_read), .source_write(pr_write),
            .source_writedata(pr_writedata), .source_readdata(pr_readdata), .source_waitrequest(pr_waitrequest),
            .ip_nreset, .ip_address, .ip_read, .ip_write, .ip_writedata, .ip_readdata, .ip_waitrequest
        );
        arria10_pr_avmm_bfm bfm (
            .clk(pr_clk), .first_word(FIRST), .last_word(LAST), .pr_nreset(ip_nreset),
            .pr_address(ip_address), .pr_read(ip_read), .pr_write(ip_write), .pr_writedata(ip_writedata),
            .pr_readdata(ip_readdata), .pr_waitrequest(ip_waitrequest), .*
        );
    end else begin : direct
        arria10_pr_avmm_bfm bfm (.first_word(FIRST), .last_word(LAST), .*);
    end
    always #4 clk = ~clk;
    initial begin
        #1;
        forever #8 pr_clk = ~pr_clk;
    end

    task automatic start_load(input logic [31:0] id);
        @(negedge clk);
        load_persona_id = id;
        load_valid = 1;
        do @(posedge clk); while (!load_ready);
        @(negedge clk);
        load_valid = 0;
        do @(posedge clk); while (!image_start_valid);
        if (image_persona_id != id)
            $fatal(1, "wrong persona selected by image provider");
        @(negedge clk);
        image_idle = 0;
    endtask

    task automatic send_word(input logic [31:0] word, input logic last);
        image_word_data = word;
        image_word_last = last;
        image_word_valid = 1;
        do @(posedge clk); while (!image_word_ready);
        @(negedge clk);
        image_word_valid = 0;
        if (last)
            image_idle = 1;
    endtask

    task automatic expect_result(input logic success, input logic [2:0] reason, input logic [2:0] terminal_status);
        do @(negedge clk); while (!load_result_valid);
        repeat (3) begin
            if (!load_result_valid || load_succeeded != success || failure_reason != reason || last_pr_status != terminal_status)
                $fatal(1, "result got success=%b reason=%d status=%d", load_succeeded, failure_reason, last_pr_status);
            @(negedge clk);
        end
        load_result_ready = 1;
        @(negedge clk);
        load_result_ready = 0;
        if (!image_idle && load_ready)
            $fatal(1, "recovery accepted while old image reader is active");
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset_n = 1;
        @(negedge clk);
        if (load_ready)
            $fatal(1, "loader ready without isolation");
        isolated = 1;

        start_load(32'd1);
        send_word(FIRST, 0);
        send_word(LAST, 1);
        expect_result(1, 0, 5);
        if (data_writes != 2)
            $fatal(1, "successful image data write count %0d", data_writes);

        crc_error = 1;
        start_load(32'd2);
        send_word(FIRST, 0);
        send_word(LAST, 1);
        expect_result(0, 2, 2);
        crc_error = 0;

        stuck_start = 1;
        start_load(32'd3);
        expect_result(0, 3, 0);
        if (!image_abort || load_ready)
            $fatal(1, "timed-out image source was not quarantined");
        image_idle = 1;
        stuck_start = 0;

        start_load(32'd4);
        image_error = 1;
        @(negedge clk);
        image_error = 0;
        expect_result(0, 1, 0);
        image_idle = 1;

        start_load(32'd5);
        do @(negedge clk); while (last_pr_status != 4);
        isolated = 0;
        expect_result(0, 4, 4);
        image_idle = 1;
        isolated = 1;

        if (CROSS_CLOCKS) begin
            start_load(32'd6);
            do @(negedge clk); while (last_pr_status != 4);
            clock_locked = 0;
            expect_result(0, 3, 4);
            image_idle = 1;
            clock_locked = 1;
        end

        start_load(32'd7);
        send_word(FIRST, 0);
        send_word(LAST, 1);
        expect_result(1, 0, 5);
        if (start_writes != (CROSS_CLOCKS ? 6 : 5) || stalled_cycles == 0)
            $fatal(1, "unexpected number of attempted PR start writes %0d", start_writes);
        $display("HAWKEYE_ARRIA10_PR_LOADER_PASS cross_clocks=%0d stall, CRC, timeout, image error, isolation, retry", CROSS_CLOCKS);
        $finish;
    end

    initial begin
        #25000;
        $fatal(1, "PR loader regression timed out");
    end
endmodule
