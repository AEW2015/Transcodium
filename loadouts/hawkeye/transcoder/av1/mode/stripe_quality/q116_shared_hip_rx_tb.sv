`timescale 1ns/1ps

module hawkeye_pio_replay_tb;
    logic pcie_clk = 0, control_clk = 0, memory_clk = 0;
    always #2 pcie_clk = !pcie_clk;
    always #4 control_clk = !control_clk;
    always #2.5 memory_clk = !memory_clk;

    logic reset = 1, link_up = 0;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0, tx_ready = 0;
    logic [3:0] cfg_address = 0;
    logic [31:0] cfg_value = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;

    typedef struct packed {
        logic [159:0] bar_data;
        logic [255:0] dma_data;
        logic [4:0] bar_capture;
        logic [3:0] dma_capture;
        logic reset_n, link, config_valid, bus_master;
        logic bar_write, tx_valid, tx_sop, tx_eop, legacy_valid, legacy_issue;
        logic [11:0] bar_address;
        logic [31:0] bar_writedata, bar_readdata;
        logic [1:0] tx_empty;
        logic [255:0] tx_tlp;
    } observation_t;
    wire observation_t observed[3];

    // Event-by-event comparison with the exact original modules and with
    // the switched-off prototype. Only the middle instance opts in.
    for (genvar variant = 0; variant < 3; variant++) begin : dut
        wire core_clk, reset_n, legacy_idle, link, bus_master, config_valid;
        wire [15:0] requester;
        wire [11:0] bar_address;
        wire bar_write, bar_selected, bulk_busy;
        wire [31:0] bar_writedata, bar_readdata, selected_read_data;
        wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error;
        wire [255:0] core_rx_tlp;
        wire hip_tx_ready, hip_tx_valid, hip_tx_sop, hip_tx_eop;
        wire [1:0] hip_tx_empty, legacy_empty;
        wire [255:0] hip_tx_tlp, legacy_tlp;
        wire legacy_valid, legacy_sop, legacy_eop, legacy_data_start, legacy_issue;
        hawkeye_mem_pkg::mem_request_t base_request [2];
        hawkeye_mem_pkg::mem_response_t bridge_response [2];
        assign base_request = '{default: '0};
        assign bridge_response = '{default: '0};
        assign bar_readdata = bar_selected ? selected_read_data : {20'habcd0, bar_address};

`define PCIE_PORTS .clk_125m(control_clk), .pcie_refclk(pcie_clk), .pcie_perst(!reset), \
    .pcie_rx('0), .pcie_tx(), .pcie_mailbox_clk(core_clk), .pcie_mailbox_reset_n(reset_n), \
    .pcie_legacy_dma_idle(legacy_idle), .bar_address, .bar_write, .bar_writedata, .bar_readdata, \
    .core_link(link), .core_bus_master(bus_master), .core_config_valid(config_valid), .core_requester(requester), \
    .core_rx_valid, .core_rx_sop, .core_rx_eop, .core_rx_error, .core_rx_tlp, \
    .hip_tx_ready, .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp, \
    .legacy_valid, .legacy_sop, .legacy_eop, .legacy_empty, .legacy_data_start, .legacy_tlp, .legacy_issue, .bulk_busy
`define PAYLOAD_PORTS .core_clk, .control_clk, .reset_n, .link_ready(link), .bus_master, .config_valid, \
    .memory_clk({2{memory_clk}}), .memory_reset_n({2{reset_n}}), .bridge_idle(2'b11), .requester_id(requester), \
    .bar_address, .bar_write, .bar_writedata, .bar_readdata(selected_read_data), .bar_selected, .bulk_busy, \
    .legacy_idle, .legacy_valid, .legacy_sop, .legacy_eop, .legacy_data_start, .legacy_empty, .legacy_tlp, .legacy_issue, \
    .rx_valid(core_rx_valid), .rx_sop(core_rx_sop), .rx_eop(core_rx_eop), .rx_error(core_rx_error), .rx_tlp(core_rx_tlp), \
    .hip_tx_ready, .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp, \
    .acquire_enable(1'b1), .isolated(1'b0), .active_banks(2'b01), .lease_valid('0), \
    .input_slot_free(4'hf), .control_persona_epoch('0), .control_stream_epoch('0), .lease_length('0), .lease_tag('0), \
    .host_release('0), .host_release_bank('0), .host_release_tag('0), .host_release_accepted(), .upload_publish(), \
    .upload_publish_target(), .capture_claim(), .upload_publish_bytes(), .input_tainted(), .dma_slot_block(), \
    .control_idle(), .core_idle(), .base_bridge_idle(), .base_request, .base_response(), .bridge_request(), .bridge_response
`define OBSERVATION assign observed[variant] = { \
    pcie.application.rx_sample, payload.rx_sample_tlp, \
    pcie.application.rx_valid_q, pcie.application.rx_sop_q, pcie.application.rx_eop_q, \
    pcie.application.rx_error_q, pcie.application.bar0_q, \
    payload.rx_sample_valid, payload.rx_sample_sop, payload.rx_sample_eop, payload.rx_sample_error, \
    reset_n, link, config_valid, bus_master, bar_write, hip_tx_valid, hip_tx_sop, hip_tx_eop, legacy_valid, legacy_issue, \
    bar_address, bar_writedata, bar_readdata, hip_tx_empty, hip_tx_tlp};

        if (variant == 0) begin : control
            hawkeye_pcie_native_mailbox_control pcie (`PCIE_PORTS);
            hawkeye_payload_transport_control #(.MEMORY_BANKS(1)) payload (`PAYLOAD_PORTS);
            `OBSERVATION
        end else if (variant == 1) begin : shared
            hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)) pcie (`PCIE_PORTS);
            hawkeye_payload_transport #(.MEMORY_BANKS(1), .RX_DATA_CAPTURED(1'b1)) payload (`PAYLOAD_PORTS);
            `OBSERVATION
        end else begin : defaults
            hawkeye_pcie_native_mailbox pcie (`PCIE_PORTS);
            hawkeye_payload_transport #(.MEMORY_BANKS(1)) payload (`PAYLOAD_PORTS);
            `OBSERVATION
        end
`undef OBSERVATION
`undef PAYLOAD_PORTS
`undef PCIE_PORTS
    end

    int cycles, back_to_back, source_bubbles, error_packets, split_beats;
    int beats_during_reset, beats_without_link, bar_writes, tx_completions, tx_stalls;
    bit last_rx_valid;

    always begin : compare
        bit app_valid, dma_valid;
        @(posedge pcie_clk);
        app_valid = rx_valid && !dut[0].control.pcie.reset;
        dma_valid = rx_valid && observed[0].reset_n;
        cycles++;
        back_to_back += int'(rx_valid && last_rx_valid);
        source_bubbles += int'(!rx_valid);
        error_packets += int'(rx_valid && rx_error);
        split_beats += int'(rx_valid && (rx_sop != rx_eop));
        beats_during_reset += int'(rx_valid && !app_valid);
        beats_without_link += int'(rx_valid && !observed[0].link);
        bar_writes += int'(observed[0].bar_write);
        tx_completions += int'(observed[0].tx_valid);
        tx_stalls += int'(observed[0].legacy_valid && !observed[0].legacy_issue && !tx_ready);
        last_rx_valid = rx_valid;
        #1ps;
        assert (observed[1] === observed[0] && observed[2] === observed[0])
            else $fatal(1, "original/default/shared diverged in cycle %0d", cycles);
        assert (observed[1].bar_data == rx_data[159:0] && observed[1].dma_data == rx_data &&
                observed[1].bar_capture == {app_valid, rx_sop, rx_eop, rx_error, rx_bar[0]} &&
                observed[1].dma_capture == {dma_valid, rx_sop, rx_eop, rx_error})
            else $fatal(1, "sample does not match current HIP beat at cycle %0d", cycles);
    end

    task automatic drive(input int unsigned index, input bit valid, input bit sop, input bit eop,
                         input bit error, input bit bar0, input logic [7:0] packet_type);
        @(negedge pcie_clk);
        // Change all four 64-bit blocks even when the HIP reports no beat.
        for (int lane = 0; lane < 8; lane++)
            rx_data[32*lane+:32] = (index + 111 + 17*lane) * (32'h5219473d ^ (31*lane));
        rx_valid = valid;
        rx_sop = sop;
        rx_eop = eop;
        rx_error = error;
        rx_bar = bar0 ? 8'h01 : 8'h02;
        rx_data[31:0] = {packet_type, 14'h0000, 10'h001};
        rx_data[63:32] = {16'h00bc, index[7:0], 8'h0f};
        rx_data[95:64] = {20'h0, 5'b10000, index[3:0], 3'b000};
    endtask

    task automatic bubble(input int count);
        for (int i = 0; i < count; i++) drive(32'h8000+i, 0, 0, 0, 0, 0, 0);
    endtask

    initial begin
        bubble(8);
        reset = 0;
        link_up = 1;
        cfg_address = 4'hf;
        cfg_value = 32'h000000bc;
        bubble(6);
        cfg_address = 4'h0;
        cfg_value = 32'h00000400;
        bubble(6);
        for (int i = 0; i < 40; i++) drive(i, 1, 1, 1, 0, 1, 8'h40);
        bubble(8);
        drive(172, 1, 1, 1, 0, 1, 8'h00);
        bubble(10);
        tx_ready = 1;
        bubble(4);
        for (int i = 0; i < 48; i++) begin
            // Whole and split completion beats, error, and bubbles
            // between bursts exercise data/control alignment.
            drive(200+i, 1, 1, 0, 0, 0, 8'h4a);
            drive(250+i, 1, 0, 1, i[0], 0, 8'h4a);
            drive(300+i, 1, 1, 1, 1, 1, 8'h40);
            drive(350+i, !i[0], 1, 1, 0, 0, 8'h4a);
            bubble(1);
        end
        drive(456, 1, 1, 1, 0, 1, 8'h00);
        link_up = 0;
        for (int i = 0; i < 12; i++) drive(460+i, 1, 1, 1, 0, 1, 8'h40);
        reset = 1;
        for (int i = 0; i < 8; i++) drive(480+i, 1, 1, 1, 0, 1, 8'h40);
        reset = 0;
        link_up = 1;
        cfg_address = 4'hf;
        cfg_value = 32'h000000bc;
        bubble(8);
        drive(500, 1, 1, 1, 0, 1, 8'h40);
        drive(501, 1, 1, 1, 0, 1, 8'h00);
        bubble(12);

        assert (back_to_back > 100 && source_bubbles > 50 && error_packets == 72 &&
                split_beats == 96 && beats_during_reset > 0 && beats_without_link > 0 &&
                bar_writes >= 40 && tx_completions >= 2 && tx_stalls > 0)
            else $fatal(1, "test coverage B2B=%0d bubbles=%0d errors=%0d split=%0d reset=%0d link=%0d BAR=%0d TX=%0d stalls=%0d",
                        back_to_back, source_bubbles, error_packets, split_beats, beats_during_reset,
                        beats_without_link, bar_writes, tx_completions, tx_stalls);
        $display("SHARED_HIP_RX_PASS cycles=%0d back_to_back=%0d source_bubbles=%0d error_packets=%0d split_beats=%0d beats_during_reset=%0d beats_without_link=%0d bar_writes=%0d tx_completions=%0d tx_stalls=%0d",
                 cycles, back_to_back, source_bubbles, error_packets, split_beats, beats_during_reset,
                 beats_without_link, bar_writes, tx_completions, tx_stalls);
        $finish;
    end
endmodule
