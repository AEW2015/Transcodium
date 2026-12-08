`timescale 1ns/1ps
module v20_capture_equivalence_tb;
    logic clk = 0;
    always #2 clk = !clk;
    logic reset = 1, link_up = 1, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h0100;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;
    logic tx_ready = 1;
    logic [31:0] mailbox_readdata = 32'h1ace_b00c;
    wire [1:0] tx_valid, sf_idle, mb_write, tx_sop, tx_eop;
    wire [255:0] tx_data[2];
    wire [1:0] tx_empty[2];
    wire [11:0] mb_address[2];
    wire [31:0] mb_wdata[2];
    int cycles = 0, received = 0, checks = 0, starts = 0, data_beats = 0, pio_writes = 0;
    int markers = 0, completions = 0, paused = 0, pattern_headers = 0;
    logic exercise_stall = 0;
    logic [7:0] scoped_seen_one = 0, scoped_seen_zero = 0;
    wire [7:0] scoped_payload = {baseline.packet_sample[107], baseline.packet_sample[131], baseline.packet_sample[142], baseline.packet_sample[145], baseline.packet_sample[101], baseline.packet_sample[103], baseline.packet_sample[133], baseline.packet_sample[134]};

    hawkeye_native_dma_mailbox_v19 baseline (
        .tx_valid(tx_valid[0]),.tx_data(tx_data[0]),.tx_empty(tx_empty[0]),.tx_sop(tx_sop[0]),.tx_eop(tx_eop[0]),
        .mailbox_address(mb_address[0]),.mailbox_write(mb_write[0]),.mailbox_writedata(mb_wdata[0]),.legacy_dma_idle(sf_idle[0]),.*
    );
    hawkeye_native_dma_mailbox trial (
        .tx_valid(tx_valid[1]),.tx_data(tx_data[1]),.tx_empty(tx_empty[1]),.tx_sop(tx_sop[1]),.tx_eop(tx_eop[1]),
        .mailbox_address(mb_address[1]),.mailbox_write(mb_write[1]),.mailbox_writedata(mb_wdata[1]),.legacy_dma_idle(sf_idle[1]),.*
    );

    always @(negedge clk) begin
        tx_ready = !exercise_stall || ((cycles%13)<5) || ((cycles%13)==11);
    end

    always @(posedge clk) begin
        #0.1;
        cycles = cycles + 1;
        if (!reset && link_up) begin
            if (trial.packet_sample !== baseline.packet_sample) $fatal(1,"scoped RX register changed sampled packet bits");
            if (trial.sg_start_write !== (baseline.bar_write && baseline.offset == 12'h138))
                $fatal(1,"SG start predicate mismatch for stored header %h",baseline.packet_sample);
            if (trial.sg_start_write) starts = starts + 1;
            if (trial.host_pattern_write !== (baseline.bar_write && baseline.offset == 12'h020))
                $fatal(1,"host pattern decode differed for %h",baseline.packet_sample);
            if (trial.host_pattern_write) pattern_headers = pattern_headers + 1;
            if (trial.host_pattern !== baseline.host_pattern || trial.state !== baseline.state ||
                trial.host_address !== baseline.host_address)
                $fatal(1,"native CQ pattern/smoke register differed");
            if (rx_valid) begin
                received = received + 1;
                scoped_seen_one = scoped_seen_one | scoped_payload;
                scoped_seen_zero = scoped_seen_zero | ~scoped_payload;
            end
            checks = checks + 1;
            if (tx_valid[0] !== tx_valid[1] || mb_write[0] !== mb_write[1] || sf_idle[0] !== sf_idle[1] ||
                baseline.sg_status !== trial.sg_status || baseline.sg_completed !== trial.sg_completed ||
                baseline.scatter.state !== trial.scatter.state || baseline.scatter.beat !== trial.scatter.beat ||
                baseline.scatter.sweeps_left !== trial.scatter.sweeps_left ||
                baseline.scatter.descriptors_left !== trial.scatter.descriptors_left)
                $fatal(1,"cycle %d SG/BAR visible state diverged",cycles);
            if (mb_write[0]) begin
                if ({mb_address[0],mb_wdata[0]} !== {mb_address[1],mb_wdata[1]}) $fatal(1,"mailbox write changed");
                pio_writes = pio_writes + 1;
            end
            if (!tx_ready) paused = paused + 1;
            if (tx_valid[0]) begin
                if ({tx_data[0],tx_empty[0],tx_sop[0],tx_eop[0]} !==
                    {tx_data[1],tx_empty[1],tx_sop[1],tx_eop[1]}) $fatal(1,"native transmit beat differs at %d",cycles);
                if (tx_sop[0] && tx_data[0][7:0] == 8'h01 && tx_data[0][31:24]==8'h60)
                    markers = markers + 1;
                else if (tx_sop[0] && tx_data[0][31:24]==8'h4a)
                    completions = completions + 1;
                else data_beats = data_beats + 1;
            end
        end
    end

    task automatic reset_application;
        @(negedge clk);
        reset = 1;
        repeat (4) @(negedge clk);
        reset = 0;
        repeat (3) @(negedge clk);
    endtask

    task automatic offer(input logic [11:0] addr, input bit wide, input logic [31:0] value,
                         input bit write_access = 1, input int fail = 0);
        @(negedge clk);
        rx_data = '0;
        rx_data[31:0] = (write_access ? 32'h40000001 : 32'h00000001) | (wide ? 32'h20000000 : 32'h0);
        if (fail==6) rx_data[1:0] = 2;
        if (fail==7) rx_data[14] = 1;
        if (fail==8) rx_data[31:24] = 8'h45;
        rx_data[63:32] = {16'h0001,8'h3a,fail==5 ? 8'h0e : 8'h0f};
        rx_data[95:64] = {20'd0,wide ? 12'h138 : addr};
        rx_data[127:96] = {20'd0,wide ? addr : 12'h138};
        rx_data[159:128] = value;
        rx_valid = 1;
        rx_sop = fail!=1;
        rx_eop = fail!=2;
        rx_error = fail==3;
        rx_bar = fail==4 ? 8'h02 : 8'h01;
        @(negedge clk);
        rx_valid = 0;
    endtask

    task automatic configure(input bit wide);
        offer(12'h100,wide,32'h00100000);
        offer(12'h108,!wide,32'h0);
        offer(12'h110,wide,32'h00001000);
        offer(12'h118,!wide,32'h0);
        offer(12'h120,wide,32'h00900000);
        offer(12'h128,!wide,32'h0);
        offer(12'h130,wide,32'h1234abcd);
    endtask

    initial begin
        reset_application();
        for (int index = 0; index < 256; index++) begin
            @(negedge clk);
            rx_data[159:128] = 32'ha53fcf71 * (index+1) ^ 32'h24168095;
            rx_data[127:96] = 32'h11235813 * (index+1);
        end
        for (int format = 0; format < 2; format++)
            for (int addr = 0; addr < 4096; addr++)
                offer(12'(addr),1'(format),32'h0);
        if (starts!=2 || pattern_headers!=2)
            $fatal(1,"the exhaustive offsets did not decode both formats");
        for (int format = 0; format < 2; format++) begin
            reset_application();
            offer(12'h020,1'(format),32'hdec0de01+32'(format));
            repeat (3) @(negedge clk);
            if (trial.host_pattern !== 32'hdec0de01+32'(format)) $fatal(1,"registered pattern missed a write");
            for (int fault=1; fault<=8; fault++) offer(12'h020,1'(format),32'hdeed0000,1,fault);
            offer(12'h020,1'(format),32'd0,0);
            repeat (3) @(negedge clk);
            if (trial.host_pattern !== 32'hdec0de01+32'(format)) $fatal(1,"malformed write changed pattern");
        end
        for (int format = 0; format < 2; format++) begin
            reset_application();
            exercise_stall = 1;
            configure(1'(format));
            for (int fault = 1; fault <= 8; fault++)
                offer(12'h138,1'(format),32'h00020001,1,fault);
            repeat (2) @(negedge clk);
            if (trial.sg_status != 0) $fatal(1,"malformed start changed idle SG status");
            offer(12'h138,1'(format),32'h00020001 | (format ? 32'h00000100 : 32'd0));
            offer(12'h130,!1'(format),32'hbadf_aced);
            offer(12'h020,!1'(format),32'h87654321);
            if (trial.host_pattern !== 0) $fatal(1,"SG-busy host write escaped gating");
            offer(12'h808,1'(format),32'h55667788);
            offer(12'h810,!1'(format),32'h11223344,0);
            wait (trial.sg_status==2 && baseline.sg_status==2);
            repeat (6) @(negedge clk);
            if (trial.sg_completed != 2 || trial.scatter.seed != 32'h1234abcd)
                $fatal(1,"normal SG write behavior changed during busy transfer");
        end
        reset_application();
        configure(0);
        bus_master = 0;
        offer(12'h138,1,32'h00010001);
        repeat (4) @(negedge clk);
        if (trial.sg_status != 4 || tx_valid != 0) $fatal(1,"offline SG start incorrectly enabled");
        if (starts!=5 || markers!=2 || completions<2 || data_beats<400 || paused<140 || pio_writes<2)
            $fatal(1,"insufficient SG proof starts=%d markers=%d completions=%d data=%d stalls=%d pio=%d",
                   starts,markers,completions,data_beats,paused,pio_writes);
        if (pattern_headers != 6) $fatal(1,"host pattern replay did not exercise both valid and SG-busy formats");
        @(negedge clk);
        link_up=0;
        repeat (2) @(negedge clk);
        if (trial.host_pattern !== 0 || baseline.host_pattern !== 0) $fatal(1,"pattern survived link loss");
        $display("V20_HOST_PATTERN_CYCLE_MATCH pattern_headers=%0d",pattern_headers);
        $display("V20_RX_CAPTURE_CYCLE_MATCH received=%d cycle_checks=%d starts=%d markers=%d data_beats=%d stalls=%d PIO_writes=%d",
                 received,checks,starts,markers,data_beats,paused,pio_writes);
        if (scoped_seen_one !== 8'hff || scoped_seen_zero !== 8'hff)
            $fatal(1,"RX101/103/107/131/133/134/142/145 did not each toggle both values");
        $display("V20_CAPTURE_BITS_BOTH_VALUES RX101,RX103,RX107,RX131,RX133,RX134,RX142,RX145");
        $finish;
    end
    initial begin
        #200000;
        $fatal(1,"timeout waiting for SG transfer");
    end
endmodule
