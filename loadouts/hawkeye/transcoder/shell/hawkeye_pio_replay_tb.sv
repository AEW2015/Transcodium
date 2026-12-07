`timescale 1ns/1ps

module hawkeye_pio_replay_tb;
    import hawkeye_frame_pkg::*;
    localparam logic [15:0] CARD = 16'h0200, HOST = 16'h0008;
    localparam logic [63:0] BANK_B = 64'h4000_0000;
    localparam logic [63:0] OUTPUT_OFFSET = 64'h00b4_0000;
    localparam int COMMAND_WORDS = ($bits(frame_command_t) + 31) / 32;
    localparam int COMPLETION_WORDS = ($bits(frame_completion_t) + 31) / 32;
    logic clk_125m = 0;
    logic pcie_clk = 0;
    logic a_memory_clk = 0, b_memory_clk = 0;
    logic reset = 1;
    logic rx_valid = 0, tx_ready = 0;
    logic [255:0] rx_data = 0;
    wire [255:0] tx_data = dut.pcie.tx_data;
    wire tx_valid = dut.pcie.tx_valid;
    wire [1:0] tx_empty = dut.pcie.tx_empty;
    logic [1:0] ready_history = 0;
    logic [7:0] tx_cycle = 0;
    logic a_ready, a_read_valid, b_ready, b_read_valid;
    wire [255:0] a_read_data, a_stored;
    wire [511:0] b_read_data, b_stored;
    wire [31:0] pr_readdata;
    wire pr_waitrequest;
    logic crc_error = 0;
    int data_writes, start_writes, stalled_cycles;
    int transactions = 0;

    always #4 clk_125m = !clk_125m;
    always #2 pcie_clk = !pcie_clk;
    always #3 a_memory_clk = !a_memory_clk;
    always #5 b_memory_clk = !b_memory_clk;

    hawkeye_prores_av1_fit dut (.clk_125m, .pr_readdata, .pr_waitrequest);
    arria10_pr_avmm_bfm pr_model (
        .clk(clk_125m), .isolated(dut.isolated), .crc_error, .stuck_start(1'b0),
        .first_word(32'h3951bc20), .last_word(32'h43fe7652),
        .pr_nreset(dut.pr_nreset), .pr_address(dut.pr_address), .pr_read(dut.pr_read),
        .pr_write(dut.pr_write), .pr_writedata(dut.pr_writedata), .pr_readdata,
        .pr_waitrequest, .data_writes, .start_writes, .stalled_cycles
    );
    pio_emif_bfm a (.clk(a_memory_clk), .read_request(dut.ddr.a_amm_read), .write_request(dut.ddr.a_amm_write),
                    .address(dut.ddr.a_amm_address), .write_data(dut.ddr.a_amm_writedata),
                    .byte_enable(dut.ddr.a_amm_byteenable), .ready(a_ready), .read_valid(a_read_valid),
                    .read_data(a_read_data), .stored_input(a_stored));
    pio_emif_bfm #(.DATA_WIDTH(512), .ADDR_WIDTH(26),
                   .OUTPUT_DATA(256'h4577def0_cafecafe_11223344_55667788)) b (
        .clk(b_memory_clk), .read_request(dut.ddr.b_amm_read), .write_request(dut.ddr.b_amm_write),
        .address(dut.ddr.b_amm_address), .write_data(dut.ddr.b_amm_writedata),
        .byte_enable(dut.ddr.b_amm_byteenable), .ready(b_ready), .read_valid(b_read_valid),
        .read_data(b_read_data), .stored_input(b_stored));

    initial begin
        // Model just the external-facing buses of the generated physical IP.
        force dut.pcie.core_clk = pcie_clk;
        force dut.pcie.hip_reset = reset;
        force dut.pcie.clear_stream = 1'b0;
        force dut.pcie.link_up = 1'b1;
        force dut.pcie.cfg_address = 4'hf;
        force dut.pcie.cfg_value = 32'h00000040;
        force dut.pcie.rx_valid = rx_valid;
        force dut.pcie.rx_sop = rx_valid;
        force dut.pcie.rx_eop = rx_valid;
        force dut.pcie.rx_error = 1'b0;
        force dut.pcie.rx_bar = 8'b1;
        force dut.pcie.rx_data = rx_data;
        force dut.pcie.tx_ready = tx_ready;
        force dut.ddr.a_memory_clk = a_memory_clk;
        force dut.ddr.b_memory_clk = b_memory_clk;
        force dut.ddr.a_memory_reset_n = dut.fit_reset_n;
        force dut.ddr.b_memory_reset_n = dut.fit_reset_n;
        force dut.ddr.a_cal_success = 1'b1;
        force dut.ddr.b_cal_success = 1'b1;
        force dut.ddr.a_cal_failed = 1'b0;
        force dut.ddr.b_cal_failed = 1'b0;
        force dut.ddr.a_amm_ready = a_ready;
        force dut.ddr.b_amm_ready = b_ready;
        force dut.ddr.a_amm_readdatavalid = a_read_valid;
        force dut.ddr.b_amm_readdatavalid = b_read_valid;
        force dut.ddr.a_amm_readdata = a_read_data;
        force dut.ddr.b_amm_readdata = b_read_data;
    end

    always @(posedge pcie_clk) begin
        ready_history <= {ready_history[0], tx_ready};
        tx_ready <= tx_cycle[1:0] != 0;
        tx_cycle <= tx_cycle + 1'b1;
        if (!reset && tx_valid && !ready_history[1])
            $fatal(1, "PCIe transmit ignored two-cycle ready latency");
    end

    task automatic receive_tlp(input logic [255:0] data);
        @(negedge pcie_clk);
        rx_data = data;
        rx_valid = 1;
        @(negedge pcie_clk);
        rx_valid = 0;
    endtask

    task automatic bar_write(input logic [31:0] offset, input logic [31:0] data);
        receive_tlp({96'd0, data, 32'd0, offset, HOST, 8'h45, 8'h0f, 32'h40000001});
    endtask

    task automatic bar_read(input logic [31:0] offset, output logic [31:0] result);
        receive_tlp({160'd0, offset, HOST, 8'h67, 8'h0f, 32'h00000001});
        do @(posedge pcie_clk); while (!tx_valid);
        if (tx_empty != 1 || tx_data[127:0] != {32'd0, HOST, 8'h67, offset[7:0], CARD, 16'h4, 32'h4a000001})
            $fatal(1, "BAR read completion mismatch offset=%h packet=%h", offset, tx_data);
        result = tx_data[159:128];
        @(negedge pcie_clk);
    endtask

    task automatic transact(input logic writing, input logic [7:0] register_address, input logic [31:0] operand,
                            input logic expected_error, output logic [31:0] result);
        logic [31:0] status;
        do bar_read(32'h818, status); while (!status[0]);
        if (status[3:1] != 0)
            $fatal(1, "unexpected mailbox status before request %h", status);
        if (writing)
            bar_write(32'h808, operand);
        bar_write(32'h810, {writing, 23'd0, register_address});
        do bar_read(32'h818, status); while (!status[1]);
        if (status[3] || status[2] != expected_error)
            $fatal(1, "control register %h returned status %h", register_address, status);
        bar_read(32'h820, result);
        bar_write(32'h828, 1);
        transactions++;
    endtask

    task automatic set_address(input logic [63:0] address);
        logic [31:0] ignored;
        transact(1, 8'h70, address[31:0], 0, ignored);
        transact(1, 8'h71, address[63:32], 0, ignored);
    endtask

    task automatic submit_frame(input logic stream, input logic [31:0] seq);
        logic [COMMAND_WORDS*32-1:0] packed_words;
        logic [31:0] ignored;
        frame_command_t command;
        command = '0;
        command.tag.persona_epoch = 1;
        command.tag.sequence_id = seq;
        command.input_buffer = {31'd0, stream};
        command.output_buffer = {31'd0, stream} + 32'd10;
        command.input_address = stream ? BANK_B : 0;
        command.output_address = command.input_address + OUTPUT_OFFSET;
        command.input_length = stream ? 40 : 8;
        command.output_capacity = 65536;
        command.pts = stream ? 9000 : 6000;
        command.dts = command.pts - 5;
        command.random_access = 1;
        packed_words = (COMMAND_WORDS*32)'(command);
        for (int word_index = 0; word_index < COMMAND_WORDS; word_index++)
            transact(1, (stream ? 8'h30 : 8'h20) + 8'(word_index), packed_words[word_index*32 +: 32], 0, ignored);
        transact(1, 8'h60 + {7'd0, stream}, 1, 0, ignored);
    endtask

    task automatic collect_frame(input logic stream, input logic [31:0] seq, input logic [127:0] expected);
        logic [COMPLETION_WORDS*32-1:0] packed_words;
        logic [31:0] status, word_read;
        frame_completion_t result;
        do transact(0, 8'h68, 0, 0, status); while (!status[4 + int'(stream)]);
        for (int word_index = 0; word_index < COMPLETION_WORDS; word_index++) begin
            transact(0, (stream ? 8'h50 : 8'h40) + 8'(word_index), 0, 0, word_read);
            packed_words[word_index*32 +: 32] = word_read;
        end
        result = packed_words[$bits(frame_completion_t)-1:0];
        if (result.tag.persona_epoch != 1 || result.tag.sequence_id != seq || result.status != 0 ||
            result.output_buffer != (stream ? 32'd11 : 32'd10) || result.output_length != 13 ||
            !result.keyframe || result.pts != (stream ? 64'd9000 : 64'd6000) || result.dts != result.pts - 5)
            $fatal(1, "stream %0d completion metadata mismatch %h", stream, result);
        transact(1, 8'h62 + {7'd0, stream}, 1, 0, word_read);
        set_address((stream ? BANK_B : 64'd0) + OUTPUT_OFFSET);
        for (int word_index = 0; word_index < 4; word_index++) begin
            transact(0, 8'h72, 0, 0, word_read);
            if ((word_index == 3 && word_read[7:0] != expected[103:96]) ||
                (word_index != 3 && word_read != expected[word_index*32 +: 32]))
                $fatal(1, "stream %0d output payload word %0d mismatch %h", stream, word_index, word_read);
        end
        transact(0, 8'h72, 0, 1, word_read);
        transact(1, 8'h64 + {7'd0, stream}, 1, 0, word_read);
        set_address((stream ? BANK_B : 64'd0) + OUTPUT_OFFSET);
        transact(0, 8'h72, 0, 1, word_read);
    endtask

    task automatic program_test_image(input logic inject_crc);
        logic [31:0] status, ignored;
        crc_error = inject_crc;
        transact(1, 8'h1a, 3, 0, ignored);
        do transact(0, 8'h1d, 0, 0, status); while (!status[0]);
        transact(1, 8'h1b, 32'h3951bc20, 0, ignored);
        do transact(0, 8'h1d, 0, 0, status); while (status[1]);
        transact(1, 8'h1c, 32'h43fe7652, 0, ignored);
        do transact(0, 8'h03, 0, 0, status); while (status[6:4] == 0);
        if ((inject_crc && (!status[8] || status[6:4] != 3 || status[11:9] != 2)) ||
            (!inject_crc && (status[8] || status[6:4] != 1 || status[11:9] != 5)))
            $fatal(1, "PIO image terminal status mismatch %h", status);
    endtask

    logic [31:0] value;
    logic [255:0] base_id;
    initial begin
        repeat (8) @(negedge pcie_clk);
        reset = 0;
        repeat (40) @(negedge pcie_clk);
        bar_read(32'h0, value);
        if (value != 32'h48454e44)
            $fatal(1, "legacy native signature changed");
        bar_read(32'h800, value);
        if (value != 32'h48434d31)
            $fatal(1, "BAR extension signature absent");
        transact(0, 8'h00, 0, 0, value);
        if (value != 32'h48534331)
            $fatal(1, "static control mailbox signature absent");

        set_address(OUTPUT_OFFSET);
        transact(0, 8'h72, 0, 1, value);
        set_address(64'd0);
        transact(1, 8'h72, 32'h01020304, 0, value);
        transact(1, 8'h72, 32'haabbccdd, 0, value);
        set_address(BANK_B + 64'd32);
        transact(1, 8'h72, 32'h11223344, 0, value);
        transact(1, 8'h72, 32'h55667788, 0, value);
        if (a_stored[63:0] != 64'haabbccdd01020304 || b_stored[319:256] != 64'h5566778811223344 || b_stored[255:0] != 0)
            $fatal(1, "posted TLP or native DDR byte order mismatch");
        set_address(BANK_B + 64'd3);
        transact(1, 8'h72, 1, 1, value);
        set_address(BANK_B + 64'h0200_0000);
        transact(1, 8'h72, 1, 1, value);

        submit_frame(0, 32'd1);
        submit_frame(1, 32'd2);
        collect_frame(0, 32'd1, 128'h01234567_08090a0b_10203040_50607080);
        collect_frame(1, 32'd2, 128'h4577def0_cafecafe_11223344_55667788);

        base_id = dut.BASE_ID;
        for (int index = 0; index < 8; index++)
            transact(1, 8'h10 + 8'(index), base_id[index*32 +:32], 0, value);
        transact(1, 8'h19, 1, 0, value);
        transact(1, 8'h18, 2, 0, value);
        transact(1, 8'h1a, 3, 0, value);
        transact(0, 8'h03, 0, 0, value);
        if (value[6:4] != 2 || start_writes != 0)
            $fatal(1, "incompatible PIO image issued a PR start");
        transact(1, 8'h18, 1, 0, value);
        program_test_image(1);
        program_test_image(0);
        transact(0, 8'h01, 0, 0, value);
        if (value != 2 || start_writes != 2 || stalled_cycles == 0)
            $fatal(1, "PIO PR recovery or PR-bus backpressure missing");
        $display("HAWKEYE_PIO_REPLAY_PASS BAR_TLPs_to_both_EMIF_banks mailbox_transactions=%0d", transactions);
        $finish;
    end

    initial begin
        #200000;
        $fatal(1, "PIO replay timed out");
    end
endmodule
