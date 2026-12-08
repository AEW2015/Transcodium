`timescale 1ns/1ps
module tb;
    reg clk = 0;
    always #2 clk = !clk;
    reg reset = 1, link_up = 0, config_valid = 1, tx_ready = 1;
    reg rx_valid = 0, rx_sop = 1, rx_eop = 1, rx_error = 0;
    reg [7:0] rx_bar = 1;
    reg [255:0] rx_data = 0;
    wire old_tx_valid, new_tx_valid, old_write, new_write;
    wire old_sop, old_eop, new_sop, new_eop;
    wire [1:0] old_empty, new_empty;
    wire [255:0] old_tx, new_tx;
    wire [11:0] old_address, new_write_address, new_read_address;
    wire [31:0] old_write_data, new_write_data;
    reg [31:0] old_value = 0, new_value = 0;
    integer cycle = 0, old_count = 0, new_count = 0, exact_reads = 0, exact_writes = 0;
    integer old_at [0:127], new_at [0:127];
    reg [255:0] old_capture [0:127], new_capture [0:127];

    function automatic [31:0] external_read(input [11:0] address, input [31:0] state);
        case (address)
            12'h400: external_read = 32'h48324331;
            12'h418: external_read = state;
            12'h448: external_read = 32'h43324831;
            12'h818: external_read = 32'h00000003;
            default: external_read = 0;
        endcase
    endfunction

    reference_mailbox reference_dut (
        .clk, .reset, .link_up, .config_valid, .bus_master(1'b1), .requester_id(16'hf812),
        .rx_valid, .rx_sop, .rx_eop, .rx_error, .rx_bar, .rx_data, .tx_ready,
        .tx_valid(old_tx_valid), .tx_data_start(), .tx_data(old_tx), .tx_empty(old_empty), .tx_sop(old_sop), .tx_eop(old_eop),
        .mailbox_address(old_address), .mailbox_write(old_write), .mailbox_writedata(old_write_data),
        .mailbox_readdata(external_read(old_address, old_value)), .legacy_dma_idle(), .block_legacy_dma(1'b0)
    );
    pipelined_mailbox candidate_dut (
        .clk, .reset, .link_up, .config_valid, .bus_master(1'b1), .requester_id(16'hf812),
        .rx_valid, .rx_sop, .rx_eop, .rx_error, .rx_bar, .rx_data, .tx_ready,
        .tx_valid(new_tx_valid), .tx_data_start(), .tx_data(new_tx), .tx_empty(new_empty), .tx_sop(new_sop), .tx_eop(new_eop),
        .mailbox_address(new_write_address), .mailbox_write(new_write), .mailbox_writedata(new_write_data),
        .mailbox_read_address(new_read_address), .mailbox_readdata(external_read(new_read_address, new_value)),
        .legacy_dma_idle(), .block_legacy_dma(1'b0)
    );

    always @(posedge clk) begin
        cycle = cycle + 1;
        if (old_write !== new_write) $fatal(1, "posted write cycle changed");
        if (old_write) begin
            if ({old_address, old_write_data} !== {new_write_address, new_write_data})
                $fatal(1, "posted write address or payload changed");
            exact_writes = exact_writes + 1;
        end
        if (old_write && old_address == 12'h418) old_value <= old_write_data;
        if (new_write && new_write_address == 12'h418) new_value <= new_write_data;
        if (old_tx_valid && tx_ready) begin
            if ({old_sop, old_eop, old_empty} !== 4'b1101) $fatal(1, "old completion framing");
            old_capture[old_count] = old_tx;
            old_at[old_count] = cycle;
            old_count = old_count + 1;
        end
        if (new_tx_valid && tx_ready) begin
            if ({new_sop, new_eop, new_empty} !== 4'b1101) $fatal(1, "new completion framing");
            new_capture[new_count] = new_tx;
            new_at[new_count] = cycle;
            new_count = new_count + 1;
        end
    end

    task automatic drive(input [7:0] format_type, input [11:0] address, input [7:0] tag, input [31:0] value);
        rx_data = 0;
        rx_data[31:24] = format_type;
        rx_data[9:0] = 1;
        rx_data[63:32] = {16'h83a0, tag, 8'h0f};
        rx_data[75:64] = format_type[5] ? 12'hfff : address;
        rx_data[107:96] = format_type[5] ? address : 12'hfff;
        rx_data[159:128] = value;
        rx_valid = 1;
    endtask

    task automatic idle(input integer cycles);
        @(negedge clk);
        rx_valid = 0;
        repeat (cycles) @(negedge clk);
    endtask

    task automatic check_new(input [11:0] address, input [7:0] tag, input [31:0] expected, input integer delay_cycles);
        integer index;
        begin
            index = exact_reads;
            if (old_count <= index || new_count <= index) $fatal(1, "missing completion %0d", index);
            if (old_capture[index] !== new_capture[index]) $fatal(1, "full 256-bit completion differs %0d", index);
            if (new_capture[index][159:128] !== expected || new_capture[index][95:64] !== {16'h83a0, tag, 1'b0, address[6:0]})
                $fatal(1, "wrong payload, requester, tag or address at %0d", index);
            if (new_at[index] - old_at[index] !== delay_cycles) $fatal(1, "wrong completion latency delta %0d", index);
            exact_reads = exact_reads + 1;
        end
    endtask

    task automatic read_case(input [7:0] kind, input [11:0] address, input [7:0] tag, input [31:0] value);
        drive(kind, address, tag, 0);
        idle(5);
        if (old_count != exact_reads + 1 || new_count != old_count) $fatal(1, "missing or duplicate serial completion");
        check_new(address, tag, value, 1);
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        link_up = 1;
        read_case(8'h00, 12'h000, 8'h01, 32'h48454e44);
        read_case(8'h20, 12'h400, 8'h02, 32'h48324331);
        read_case(8'h00, 12'h448, 8'h03, 32'h43324831);
        read_case(8'h20, 12'h818, 8'h04, 32'h3);
        read_case(8'h00, 12'hff8, 8'h05, 0);

        // Write before read, then read before write on successive HIP beats.
        drive(8'h60, 12'h418, 0, 32'h11223344);
        @(negedge clk);
        drive(8'h00, 12'h418, 8'h06, 0);
        idle(5);
        check_new(12'h418, 8'h06, 32'h11223344, 1);
        drive(8'h20, 12'h418, 8'h07, 0);
        @(negedge clk);
        drive(8'h40, 12'h418, 0, 32'haabbccdd);
        idle(5);
        check_new(12'h418, 8'h07, 32'h11223344, 1);
        read_case(8'h00, 12'h418, 8'h08, 32'haabbccdd);

        // RX66 is the 3DW alignment bit. No completion for malformed requests.
        drive(8'h00, 12'h404, 8'h09, 0);
        @(negedge clk);
        drive(8'h20, 12'h404, 8'h0a, 0);
        @(negedge clk);
        drive(8'h00, 12'h400, 8'h0b, 0); rx_data[14] = 1;
        @(negedge clk);
        drive(8'h00, 12'h400, 8'h0c, 0); rx_data[39:32] = 8'hff;
        @(negedge clk);
        drive(8'h00, 12'h400, 8'h0d, 0); rx_bar = 0;
        @(negedge clk);
        drive(8'h00, 12'h400, 8'h0e, 0); rx_bar = 1; rx_eop = 0;
        @(negedge clk);
        drive(8'h00, 12'h400, 8'h0f, 0); rx_eop = 1; rx_error = 1;
        idle(5);
        rx_error = 0;
        if (old_count != exact_reads || new_count != exact_reads) $fatal(1, "malformed BAR received a completion");

        tx_ready = 0;
        drive(8'h00, 12'h418, 8'h10, 0);
        idle(5);
        if (!old_tx_valid || !new_tx_valid || old_tx !== new_tx) $fatal(1, "response did not hold under backpressure");
        repeat (3) begin
            @(negedge clk);
            if (!old_tx_valid || !new_tx_valid || old_tx !== new_tx || new_tx[159:128] !== 32'haabbccdd)
                $fatal(1, "stalled completion changed");
        end
        tx_ready = 1;
        repeat (3) @(negedge clk);
        check_new(12'h418, 8'h10, 32'haabbccdd, 0);

        tx_ready = 0;
        drive(8'h00, 12'h418, 8'h11, 0);
        idle(1);
        link_up = 0;
        repeat (3) @(negedge clk);
        link_up = 1;
        tx_ready = 1;
        idle(4);
        if (old_count != exact_reads || new_count != exact_reads) $fatal(1, "stale response after link loss");

        config_valid = 0;
        drive(8'h60, 12'h418, 0, 32'hdeadbeef);
        idle(4);
        if (old_value !== 32'haabbccdd || new_value !== old_value) $fatal(1, "invalid config allowed posted write");
        config_valid = 1;
        read_case(8'h20, 12'h418, 8'h12, 32'haabbccdd);

        // A new read can enter as the preceding non-posted completion advances.
        drive(8'h00, 12'h400, 8'h13, 0);
        @(negedge clk);
        drive(8'h20, 12'h448, 8'h14, 0);
        idle(5);
        if (old_count != exact_reads + 2 || new_count != old_count) $fatal(1, "lost adjacent request");
        check_new(12'h400, 8'h13, 32'h48324331, 1);
        check_new(12'h448, 8'h14, 32'h43324831, 1);

        tx_ready = 0;
        drive(8'h20, 12'h418, 8'h15, 0);
        idle(1);
        reset = 1;
        idle(3);
        reset = 0;
        tx_ready = 1;
        idle(4);
        if (old_count != exact_reads || new_count != exact_reads) $fatal(1, "stale response after reset");
        $display("BAR_READ_STAGE_PASS reads=%0d writes=%0d invalid=7 extra_cycles_unstalled=1", exact_reads, exact_writes);
        $finish;
    end
endmodule
