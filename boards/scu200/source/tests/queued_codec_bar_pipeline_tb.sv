`timescale 1ns/1ps

module queued_codec_bar_pipeline_tb;
    logic clk = 0, reset = 1;
    always #2 clk = ~clk;
    logic reset_request, mmio_valid = 0, mmio_write = 0, mmio_ready, mmio_read_valid;
    logic [11:0] mmio_address;
    logic [31:0] mmio_write_data, mmio_read_data;
    logic submit_valid;
    int dispatches = 0;
    int spans_checked = 0;
    always @(posedge clk) if (submit_valid) dispatches <= dispatches+1;

    logic result_valid = 0, result_slot, result_ready, result_key;
    logic [31:0] result_tag, result_bytes, result_transferred;
    logic [63:0] result_pts;
    logic [7:0] result_status;

    queued_codec_bar dut (
        .clk, .reset, .platform_ready(1'b1), .codec_needs_independent(1'b0),
        .external_reset_request(1'b0), .reset_ack(reset_request),
        .scheduler_quiesce(reset_request), .reset_request,
        .mmio_valid, .mmio_write, .mmio_ready, .mmio_address, .mmio_write_data,
        .mmio_write_keep(4'hf), .mmio_read_valid, .mmio_read_ready(1'b1), .mmio_read_data,
        .telemetry_epoch(), .telemetry_epoch_advance(), .telemetry_read_data(32'd0),
        .submit_valid, .submit_ready(1'b1), .submit_tag(), .submit_bytes(), .submit_capacity(),
        .submit_pts(), .submit_source(), .submit_destination(),
        .result_valid, .result_slot, .result_ready, .result_tag, .result_bytes, .result_transferred,
        .result_pts, .result_key, .result_status
    );

    task automatic write_word(input logic [11:0] addr, input logic [31:0] value);
        mmio_valid = 1;
        mmio_write = 1;
        mmio_address = addr;
        mmio_write_data = value;
        @(posedge clk);
        if (!mmio_ready) $fatal(1,"BAR write stalled");
        @(negedge clk);
        mmio_valid = 0;
    endtask

    task automatic expect_word(input logic [11:0] addr, input logic [31:0] expected);
        mmio_valid = 1;
        mmio_write = 0;
        mmio_address = addr;
        @(negedge clk);
        if (!mmio_read_valid || mmio_read_data !== expected)
            $fatal(1,"BAR address %h expected %h got %h",addr,expected,mmio_read_data);
        mmio_valid = 0;
    endtask

    task automatic submit(input int seq);
        logic [11:0] base;
        base = seq[0] ? 12'h080 : 12'h040;
        write_word(base, 32'(seq));
        write_word(base+4, 0);
        write_word(base+8, 32'h4910+32'(seq));
        write_word(base+12, 256);
        write_word(base+16, 256);
        write_word(base+20, 32'h1000);
        write_word(base+24, 0);
        write_word(base+28, 32'h2000);
        write_word(base+32, 0);
        write_word(base+36, 32'h330+32'(seq));
        write_word(base+40, 0);
        write_word(base+44, 0);
        write_word(12'h010, 32'(seq+1));
    endtask

    task automatic offer(input int seq);
        result_valid = 1;
        result_slot = seq[0];
        result_tag = 32'h4910+32'(seq);
        result_pts = 64'h330+64'(seq);
        result_key = !seq[0];
        result_bytes = 7+32'(seq);
        result_transferred = result_bytes;
        result_status = 0;
    endtask

    task automatic check_address_span(input logic [63:0] address, input logic [31:0] bytes);
        logic [64:0] last_block;
        last_block = {1'b0,address} + (({33'd0,bytes} - 1) & ~65'd31);
        if (dut.address_span_valid(address,bytes) !== !last_block[64])
            $fatal(1,"DMA address span differs address=%h bytes=%h",address,bytes);
        spans_checked++;
    endtask

    initial begin
        for (int offset = 0; offset < 32; offset++)
            for (int length = 0; length <= 1025; length++) begin
                check_address_span(64'hffff_ffff_ffff_ffe0 - 64'(32*offset), 32'(length));
                check_address_span(64'(32*offset), 32'(length));
            end
        check_address_span(64'hffff_fffe_ffff_ffe0,32'hffff_ffff);
        check_address_span(64'hffff_ffff_0000_0020,32'hffff_ffe0);
        check_address_span(64'hffff_ffff_0000_0020,32'hffff_ffe1);
        $display("SCU200_BAR_DMA_ADDRESS_SPAN_PASS cases=%0d",spans_checked);
        repeat (4) @(negedge clk);
        reset = 0;
        submit(0);
        submit(1);
        repeat (3) @(negedge clk);
        if (dispatches != 2) $fatal(1,"Expected both descriptors to dispatch");

        offer(0);
        @(posedge clk);
        if (!result_ready) $fatal(1,"First result was not accepted");
        @(negedge clk);
        offer(1);
        @(posedge clk);
        if (result_ready) $fatal(1,"Second result accepted before publish");
        @(negedge clk);
        @(posedge clk);
        if (!result_ready) $fatal(1,"Second result was not accepted");
        @(negedge clk);
        result_valid = 0;
        @(negedge clk);

        expect_word(12'h014, 2);
        expect_word(12'h008, 1);
        expect_word(12'h108, 32'h4910);
        expect_word(12'h110, 7);
        expect_word(12'h118, 32'h330);
        expect_word(12'h140, 1);
        expect_word(12'h148, 32'h4911);
        expect_word(12'h150, 8);
        expect_word(12'h158, 32'h331);
        write_word(12'h018, 1);
        write_word(12'h018, 2);

        submit(2);
        repeat (2) @(negedge clk);
        offer(2);
        mmio_valid = 1;
        mmio_write = 1;
        mmio_address = 12'h01c;
        mmio_write_data = 1;
        @(posedge clk);
        if (result_ready) $fatal(1,"Result accepted during software reset");
        @(negedge clk);
        result_valid = 0;
        mmio_valid = 0;
        repeat (4) @(negedge clk);
        expect_word(12'h00c, 1);
        expect_word(12'h014, 0);
        expect_word(12'h108, 0);

        $display("QUEUED_CODEC_BAR_PIPELINE_PASS");
        $finish;
    end
    initial begin
        #10000;
        $fatal(1,"BAR pipeline test timed out");
    end
endmodule
