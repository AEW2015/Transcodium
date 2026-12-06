`timescale 1ns/1ps

module avc_pcie_tb;
    logic clk = 0, reset = 1;
    always #2 clk = !clk;

    logic [255:0] cq_data = 0;
    logic [87:0] cq_user = 0;
    logic [7:0] cq_keep = 0;
    logic cq_valid = 0, cq_last = 1, cc_ready = 0;
    wire [1:0] cq_ready, cc_valid, cc_last;
    wire [255:0] cc_data [2];
    wire [7:0] cc_keep [2];
    int expected_bytes;
    logic [31:0] expected_crc;
    logic [7:0] tag = 0;

    for (genvar enabled = 0; enabled < 2; enabled++) begin : endpoint
        logic mmio_valid, mmio_write, mmio_ready, mmio_read_valid, mmio_read_ready;
        logic [11:0] mmio_address;
        logic [31:0] mmio_write_data, mmio_read_data;
        logic [3:0] mmio_write_keep;
        logic reset_request;

        queued_codec_cq_cc completer (
            .clk, .reset, .quiesce(1'b0), .completer_idle(),
            .cq_data, .cq_user, .cq_keep, .cq_valid, .cq_last, .cq_ready(cq_ready[enabled]),
            .cc_data(cc_data[enabled]), .cc_user(), .cc_keep(cc_keep[enabled]),
            .cc_valid(cc_valid[enabled]), .cc_last(cc_last[enabled]), .cc_ready,
            .mmio_valid, .mmio_write, .mmio_ready, .mmio_address, .mmio_write_data,
            .mmio_write_keep, .mmio_read_valid, .mmio_read_ready, .mmio_read_data
        );

        queued_codec_bar #(.AVC_SELFTEST(enabled == 1), .INPUT_FOURCC(32'h66706369)) bar (
            .clk, .reset, .platform_ready(1'b1), .codec_needs_independent(1'b1),
            .external_reset_request(1'b0), .reset_ack(reset_request), .scheduler_quiesce(1'b0), .reset_request,
            .mmio_valid, .mmio_write, .mmio_ready, .mmio_address, .mmio_write_data,
            .mmio_write_keep, .mmio_read_valid, .mmio_read_ready, .mmio_read_data,
            .telemetry_epoch(), .telemetry_epoch_advance(), .telemetry_read_data(32'h54505131),
            .submit_valid(), .submit_ready(1'b0), .submit_tag(), .submit_bytes(), .submit_capacity(),
            .submit_pts(), .submit_source(), .submit_destination(),
            .result_valid(1'b0), .result_slot(1'b0), .result_ready(),
            .result_tag(32'd0), .result_bytes(32'd0), .result_transferred(32'd0),
            .result_pts(64'd0), .result_key(1'b0), .result_status(8'd0)
        );
    end

    task automatic request(input bit write_word, input logic [11:0] address, input logic [31:0] data);
        @(negedge clk);
        while (cq_ready != 2'b11) @(negedge clk);
        cq_data = 0;
        cq_data[11:0] = address;
        cq_data[74:64] = 1;
        cq_data[78:75] = write_word ? 4'd1 : 4'd0;
        cq_data[95:80] = 16'h1234;
        cq_data[103:96] = tag;
        cq_data[159:128] = data;
        cq_user[40] = 1;
        cq_user[3:0] = 4'hf;
        cq_keep = write_word ? 8'h1f : 8'h0f;
        cq_valid = 1;
        @(negedge clk);
        cq_valid = 0;
    endtask

    task automatic read_bars(input logic [11:0] address,
                             output logic [31:0] disabled_value, enabled_value);
        tag++;
        request(0, address, 0);
        while (cc_valid != 2'b11) @(negedge clk);
        disabled_value = cc_data[0][127:96];
        enabled_value = cc_data[1][127:96];
        repeat (3) begin
            for (int i = 0; i < 2; i++) begin
                if (!cc_valid[i] || !cc_last[i] || cc_keep[i] != 8'h0f ||
                    cc_data[i][71:64] != tag || cc_data[i][63:48] != 16'h1234 ||
                    cc_data[i][45:32] != 14'd1 ||
                    cc_data[i][127:96] != (i == 0 ? disabled_value : enabled_value))
                    $fatal(1, "Invalid PCIe completion for BAR address %03x", address);
            end
            @(negedge clk);
        end
        cc_ready = 1;
        @(negedge clk);
        cc_ready = 0;
    endtask

    task automatic check_word(input logic [11:0] address,
                              input logic [31:0] disabled_expected, enabled_expected);
        logic [31:0] disabled_value, enabled_value;
        read_bars(address, disabled_value, enabled_value);
        if (disabled_value != disabled_expected || enabled_value != enabled_expected)
            $fatal(1, "BAR %03x returned %08x/%08x, expected %08x/%08x",
                   address, disabled_value, enabled_value, disabled_expected, enabled_expected);
    endtask

    initial begin : replay
        logic [31:0] absent, status;
        if (!$value$plusargs("expect_bytes=%d", expected_bytes) ||
            !$value$plusargs("expect_crc=%h", expected_crc))
            $fatal(1, "Provide the independent AVC byte-count and CRC oracle");
        repeat (2) begin
            repeat (4) @(negedge clk);
            reset = 0;
            check_word(12'h000, 32'h53435003, 32'h53435003);
            check_word(12'h028, 32'h66706369, 32'h66706369);
            check_word(12'h180, 0, 32'h31435641);
            check_word(12'h184, 0, 0);
            check_word(12'h188, 0, 0);
            check_word(12'h18c, 0, 0);
            check_word(12'h200, 32'h54505131, 32'h54505131);
            status = 0;
            for (int i = 0; i < 40 && status == 0; i++) begin
                #1ms;
                read_bars(12'h184, absent, status);
            end
            if (absent != 0 || status != 1) $fatal(1, "AVC test status %08x/%08x", absent, status);
            request(1, 12'h188, 32'hdeadbeef);
            request(1, 12'h01c, 1);
            check_word(12'h00c, 1, 1);
            check_word(12'h184, 0, 1);
            check_word(12'h188, 0, 32'(expected_bytes));
            check_word(12'h18c, 0, expected_crc);
            reset = 1;
        end
        $display("SCU200_AVC_PCIE_RTL_PASS resets=2 bytes=%0d crc32=%08x", expected_bytes, expected_crc);
        $finish;
    end

    initial begin
        #100ms;
        $fatal(1, "PCIe AVC self-test watchdog");
    end
endmodule
