// One outstanding DMA read. All supported packets occupy one Avalon-ST beat.
module hawkeye_native_dma_mailbox #(
    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0,
    parameter bit RX_PAYLOAD_CAPTURED = 1'b0,
    parameter bit RX_WRITE_PAIR_CAPTURED = 1'b0,
    parameter bit SPLIT_LOCAL_DECODE = 1'b0,
    parameter bit SPECULATIVE_TX_OFFER = 1'b0,
    parameter bit LEGACY_DIAGNOSTICS = 1'b1,
    parameter bit EXTENDED_PAYLOAD_BAR = 1'b0
) (
    input  wire         clk, reset,
    input  wire         link_up, bus_master, config_valid,
    input  wire [15:0]  requester_id,
    input  wire         rx_valid, rx_sop, rx_eop, rx_error,
    input  wire [7:0]   rx_bar,
    input  wire [255:0] rx_data,
    input  wire         rx_write_pair,
    input  wire         tx_ready,
    output logic        tx_valid,
    output logic [255:0] tx_data,
    output logic [1:0]  tx_empty,
    output logic        tx_sop, tx_eop,
    output wire [11:0]   mailbox_address,
    output wire          mailbox_write,
    output wire [31:0]   mailbox_writedata,
    input  wire [31:0]   mailbox_readdata,
    input  wire [2:0][31:0] mailbox_read_sources,
    input  wire [2:0]    mailbox_read_select,
    output wire          legacy_dma_idle,
    input wire block_legacy_dma
);
    typedef enum logic [2:0] {IDLE, WRITE_HOST, READ_HOST, WAIT_READ, PASSED, FAILED} dma_state;
    dma_state state;
    logic [63:0] host_address;
    logic [31:0] host_pattern;
    logic [23:0] watchdog;

    // The host exercises one BAR read at a time. Its completion has priority
    // over sending a new DMA request. Posted BAR writes need no completion.
    logic completion_pending;
    // Keep RX qualification and completion-bank capacity on separate
    // registers. The source selection travels with the captured read metadata.
    (* preserve, dont_retime *) logic read_valid_q, read_capacity_q;
    logic [15:0] read_requester_q;
    logic [7:0] read_tag_q;
    logic [6:0] read_address_q;
    wire read_snapshot = read_valid_q && read_capacity_q;
    logic [15:0] completion_requester;
    logic [7:0] completion_tag;
    logic [6:0] completion_address;
    logic completion_slot;
    wire [31:0] completion_payload;

    logic [159:0] rx_sample;
    (* preserve *) logic rx_valid_q, rx_enabled_q;
    logic rx_sop_q, rx_eop_q, rx_error_q, bar0_q;
    logic [255:0] next_tx_data;
    logic [1:0] next_tx_empty;

    // Sample reset on the same edge as valid and the shared RX data.
    always_ff @(posedge clk) begin
        rx_valid_q <= rx_valid;
        rx_enabled_q <= !reset;
    end
    wire rx_accepted = rx_valid_q && rx_enabled_q;
    if (RX_PAYLOAD_CAPTURED) begin : shared_rx_payload
        assign {rx_sop_q, rx_eop_q, rx_error_q, bar0_q, rx_sample} =
               {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data[159:0]};
    end else begin : private_rx_payload
        always_ff @(posedge clk)
            {rx_sop_q, rx_eop_q, rx_error_q, bar0_q, rx_sample} <=
            {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data[159:0]};
    end

    wire [31:0] dw0 = rx_sample[31:0];
    wire [31:0] dw1 = rx_sample[63:32];
    wire [31:0] dw2 = rx_sample[95:64];
    wire [31:0] payload = rx_sample[159:128];
    wire [11:0] offset = dw0[29] ? rx_sample[107:96] : dw2[11:0];
    wire packet = rx_accepted && rx_sop_q && rx_eop_q && !rx_error_q;
    wire bar_header = packet && bar0_q && dw0[9:0] == 10'd1 &&
                      dw1[7:0] == 8'h0f && offset[2:0] == 0 && !dw0[14];
    wire bar_read = bar_header && (dw0[31:24] == 8'h00 || dw0[31:24] == 8'h20);
    // The optional sideband samples this pair on the shared payload edge.
    wire write_pair = RX_WRITE_PAIR_CAPTURED ? rx_write_pair : (dw1[3] && !dw0[14]);
    wire write_header = packet && bar0_q && dw0[9:0] == 10'd1 &&
                        dw1[7:4] == 4'h0 && dw1[2:0] == 3'h7 &&
                        offset[2:0] == 0 && write_pair;
    wire bar_write = write_header && (dw0[31:24] == 8'h40 || dw0[31:24] == 8'h60);
    assign mailbox_address = offset;
    wire bulk_bar = offset >= 12'h400 && offset < (EXTENDED_PAYLOAD_BAR ? 12'h600 : 12'h500);
    wire legacy_bar_write = bar_write && !block_legacy_dma;
    assign mailbox_write = bar_write && (offset[11] || bulk_bar) && !reset && link_up && config_valid;
    assign mailbox_writedata = payload;
    wire dma_packet = (state == WRITE_HOST || state == READ_HOST) && bus_master;
    wire busy = state == WRITE_HOST || state == READ_HOST || state == WAIT_READ;
    // The opt-in consumer gates issue and valid on link and reset itself.
    wire tx_allowed = config_valid && (SPECULATIVE_TX_OFFER || (!reset && link_up));

    wire sg_busy, sg_pending, sg_sop, sg_eop;
    wire [255:0] sg_data;
    wire [1:0] sg_empty;
    wire [31:0] sg_status, sg_completed;
    assign legacy_dma_idle = !busy && !sg_busy;
    wire completion_offer = tx_allowed && completion_pending && !(sg_pending && !sg_sop);
    wire sg_offer = tx_allowed && sg_pending && !completion_offer;
    wire smoke_offer = tx_allowed && dma_packet && !completion_offer && !sg_offer;
    wire completion_issue = tx_ready && completion_offer;
    wire sg_issue = tx_ready && sg_offer;
    wire smoke_issue = tx_ready && smoke_offer;
    assign tx_valid = completion_offer || sg_offer || smoke_offer;
    assign tx_data = next_tx_data;
    assign tx_empty = next_tx_empty;
    assign tx_sop = !sg_offer || sg_sop;
    assign tx_eop = !sg_offer || sg_eop;

`ifdef HAWKEYE_DMA_SG
    if (LEGACY_DIAGNOSTICS) begin : diagnostic_scatter
        native_sg_writer scatter (
            .clk(clk), .reset(reset || !link_up), .enable(bus_master && config_valid),
            .requester_id(requester_id), .bar_write(legacy_bar_write), .offset(offset), .value(payload),
            .stalled_by_smoke(busy), .tx_issue(sg_issue), .busy(sg_busy), .pending(sg_pending),
            .sop(sg_sop), .eop(sg_eop), .data(sg_data), .empty(sg_empty),
            .status(sg_status), .completed(sg_completed)
        );
    end else begin : no_diagnostic_scatter
        assign {sg_busy, sg_pending, sg_sop, sg_eop, sg_data, sg_empty, sg_status, sg_completed} = '0;
    end
`else
    assign {sg_busy, sg_pending, sg_sop, sg_eop, sg_data, sg_empty, sg_status, sg_completed} = '0;
`endif

    function automatic logic [31:0] local_register_data(input logic [11:0] address);
        case (address)
            12'h000: return 32'h48454e44; // HEND
            12'h008: return {29'b0, state == FAILED, state == PASSED, busy};
            12'h010: return host_address[31:0];
            12'h018: return host_address[63:32];
            12'h020: return host_pattern;
            12'h140: return sg_status;
            12'h150: return sg_completed;
`ifdef HAWKEYE_DMA_SG
            12'h148: return LEGACY_DIAGNOSTICS ? 32'h48534731 : 32'd0; // HSG1
`endif
            default: return 32'd0;
        endcase
    endfunction

    always_comb begin
        next_tx_data = '0;
        next_tx_empty = 2'd2; // Two qwords for a four-dword Memory Read header.
        if (sg_offer) begin
            next_tx_data = sg_data;
            next_tx_empty = sg_empty;
        end else if (completion_offer) begin
            next_tx_data[31:0] = 32'h4a000001;
            next_tx_data[63:32] = {requester_id, 4'b0, 12'd4};
            next_tx_data[95:64] = {completion_requester, completion_tag, 1'b0, completion_address};
            // The host uses only qword-aligned BAR registers.
            next_tx_data[159:128] = completion_payload;
            next_tx_empty = 2'd1;
        end else if (state == WRITE_HOST || state == READ_HOST) begin
            next_tx_data[31:0] = state == WRITE_HOST ? 32'h60000001 : 32'h20000001;
            next_tx_data[63:32] = {requester_id, 8'd0, 8'h0f};
            next_tx_data[95:64] = host_address[63:32];
            next_tx_data[127:96] = host_address[31:0];
            if (state == WRITE_HOST) begin
                next_tx_data[159:128] = host_pattern;
                next_tx_empty = 2'd1;
            end
        end
    end

    wire external_bar_read = offset[11] || bulk_bar;
    // Metadata and same-edge read data enter the spare bank together.
    // PIO/C2H already delay their address and data by one edge.
    always_ff @(posedge clk) begin
        read_requester_q <= dw1[31:16];
        read_tag_q <= dw1[15:8];
        read_address_q <= offset[6:0];
    end
    if (SPLIT_COMPLETION_SOURCES) begin : split_completion
        wire [31:0] response[2];
        for (genvar bank = 0; bank < 2; bank++) begin : snapshot
            wire [31:0] local_data;
            (* preserve *) logic [31:0] pio_data, h2c_data, c2h_data;
            (* preserve *) logic [3:0] source_select;
            // Freeze the first-edge data when the spare bank is
            // published. Capture both staged sources on the publish edge.
            always_ff @(posedge clk) begin
                if (completion_slot != (bank != 0)) begin
                    if (read_snapshot) begin
                        pio_data <= mailbox_read_sources[0];
                        c2h_data <= mailbox_read_sources[2];
                    end else begin
                        h2c_data <= mailbox_read_sources[1];
                        source_select <= {mailbox_read_select & {3{external_bar_read}}, !external_bar_read};
                    end
                end
            end
            if (SPLIT_LOCAL_DECODE) begin : decoded_local
                // Sample the one-hot address and all volatile data together.
                // Once published, neither changes until this bank is spare.
                logic [7:0] address_select;
                logic [31:0] status_q, host_lo_q, host_hi_q, pattern_q, sg_status_q, sg_completed_q;
                always_ff @(posedge clk) begin
                    if (!read_snapshot && completion_slot != (bank != 0)) begin
                        address_select <= {offset[11:3] == 9'h02a, // 0x150
                                           offset[11:3] == 9'h029, // 0x148
                                           offset[11:3] == 9'h028, // 0x140
                                           offset[11:3] == 9'h004, // 0x020
                                           offset[11:3] == 9'h003, // 0x018
                                           offset[11:3] == 9'h002, // 0x010
                                           offset[11:3] == 9'h001, // 0x008
                                           offset[11:3] == 9'h000}; // 0x000
                        status_q <= {29'b0, state == FAILED, state == PASSED, busy};
                        host_lo_q <= host_address[31:0];
                        host_hi_q <= host_address[63:32];
                        pattern_q <= host_pattern;
                        sg_status_q <= sg_status;
                        sg_completed_q <= sg_completed;
                    end
                end
`ifdef HAWKEYE_DMA_SG
                wire [31:0] sg_signature = LEGACY_DIAGNOSTICS ? 32'h48534731 : 32'd0;
`else
                wire [31:0] sg_signature = 32'd0;
`endif
                assign local_data = ({32{address_select[0]}} & 32'h48454e44) |
                                    ({32{address_select[1]}} & status_q) |
                                    ({32{address_select[2]}} & host_lo_q) |
                                    ({32{address_select[3]}} & host_hi_q) |
                                    ({32{address_select[4]}} & pattern_q) |
                                    ({32{address_select[5]}} & sg_status_q) |
                                    ({32{address_select[6]}} & sg_signature) |
                                    ({32{address_select[7]}} & sg_completed_q);
            end else begin : original_local
                logic [31:0] local_data_q;
                always_ff @(posedge clk)
                    if (!read_snapshot && completion_slot != (bank != 0))
                        local_data_q <= local_register_data({offset[11:3], 3'b000});
                assign local_data = local_data_q;
            end
            assign response[bank] = ({32{source_select[0]}} & local_data) |
                                    ({32{source_select[1]}} & pio_data) |
                                    ({32{source_select[2]}} & h2c_data) |
                                    ({32{source_select[3]}} & c2h_data);
        end
        assign completion_payload = response[completion_slot];
    end else begin : combined_completion
        logic [31:0] completion_data[2];
        logic read_pio_q, read_c2h_q;
        always_ff @(posedge clk) begin
            read_pio_q <= external_bar_read && mailbox_read_select[0];
            read_c2h_q <= external_bar_read && mailbox_read_select[2];
            if (read_snapshot) begin
                if (read_pio_q)
                    completion_data[!completion_slot] <= mailbox_read_sources[0];
                if (read_c2h_q)
                    completion_data[!completion_slot] <= mailbox_read_sources[2];
            end else begin
                completion_data[!completion_slot] <= external_bar_read ? mailbox_readdata :
                                                    local_register_data(offset);
            end
        end
        assign completion_payload = completion_data[completion_slot];
    end

    always_ff @(posedge clk) begin
        if (reset || !link_up) begin
            completion_pending <= 0;
            read_valid_q <= 0;
            read_capacity_q <= 0;
            completion_requester <= 0;
            completion_tag <= 0;
            completion_address <= 0;
            completion_slot <= 0;
        end else begin
            read_valid_q <= bar_read;
            read_capacity_q <= !read_snapshot && (!completion_pending || completion_issue);
            if (completion_issue)
                completion_pending <= 0;
            if (read_snapshot) begin
                completion_pending <= 1;
                completion_requester <= read_requester_q;
                completion_tag <= read_tag_q;
                completion_address <= read_address_q;
                completion_slot <= !completion_slot;
            end
        end
    end

    if (LEGACY_DIAGNOSTICS) begin : diagnostic_smoke
        always_ff @(posedge clk) begin
            if (reset || !link_up) begin
                state <= IDLE;
                host_address <= 0;
                host_pattern <= 0;
                watchdog <= 0;
            end else begin
                if (legacy_bar_write && !busy && !sg_busy && state != FAILED) begin
                    case (offset)
                        12'h010: host_address[31:0] <= payload;
                        12'h018: host_address[63:32] <= payload;
                        12'h020: host_pattern <= payload;
                        12'h028: if (payload == 1) begin
                            if (host_address[2:0] == 0 && host_address != 0 &&
                                bus_master && config_valid)
                                state <= WRITE_HOST;
                            else
                                state <= FAILED;
                        end
                        default: begin end
                    endcase
                end

                watchdog <= busy ? watchdog + 1'b1 : 24'b0;
                if (busy && (!bus_master || (&watchdog))) begin
                    state <= FAILED;
                end else if (smoke_issue) begin
                    if (state == WRITE_HOST)
                        state <= READ_HOST;
                    else if (state == READ_HOST)
                        state <= WAIT_READ;
                end else if (state == WAIT_READ && rx_accepted && rx_sop_q &&
                             (dw0[28:24] == 5'b01010)) begin
                    // Ordered read completion confirms that the posted write is visible.
                    if (packet && dw0[31:24] == 8'h4a && !dw0[14] && dw0[9:0] == 1 &&
                        dw1[15:12] == 0 && dw1[11:0] == 4 &&
                        dw2[31:16] == requester_id && dw2[15:8] == 0 &&
                        dw2[6:0] == host_address[6:0] && payload == host_pattern)
                        state <= PASSED;
                    else
                        state <= FAILED;
                end
            end
        end
    end else begin : no_diagnostic_smoke
        assign state = IDLE;
        assign host_address = '0;
        assign host_pattern = '0;
        assign watchdog = '0;
    end
endmodule
