// One outstanding DMA read. All supported packets occupy one Avalon-ST beat.
module hawkeye_native_dma_mailbox (
    input  wire         clk, reset,
    input  wire         link_up, bus_master, config_valid,
    input  wire [15:0]  requester_id,
    input  wire         rx_valid, rx_sop, rx_eop, rx_error,
    input  wire [7:0]   rx_bar,
    input  wire [255:0] rx_data,
    input  wire         tx_ready,
    output logic        tx_valid,
    output logic [255:0] tx_data,
    output logic [1:0]  tx_empty,
    output logic        tx_sop, tx_eop,
    output wire [11:0]   mailbox_address,
    output wire          mailbox_write,
    output wire [31:0]   mailbox_writedata,
    input  wire [31:0]   mailbox_readdata,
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
    logic [15:0] completion_requester;
    logic [7:0] completion_tag;
    logic [6:0] completion_address;
    // The admitted read snapshots both data sources. Select after the
    // capture so the external BAR read mux does not feed the local decode mux.
    logic [31:0] completion_local_data, completion_mailbox_data;
    logic completion_is_mailbox;

    logic [159:0] rx_sample;
    logic rx_valid_q, rx_sop_q, rx_eop_q, rx_error_q, bar0_q;
    logic [255:0] next_tx_data;
    logic [1:0] next_tx_empty;

    // Pipeline the Hard IP pins before decoding TLPs in fabric.
    always_ff @(posedge clk) begin
        rx_sample <= rx_data[159:0];
        rx_valid_q <= rx_valid && !reset;
        rx_sop_q <= rx_sop;
        rx_eop_q <= rx_eop;
        rx_error_q <= rx_error;
        bar0_q <= rx_bar[0];
    end

    wire [31:0] dw0 = rx_sample[31:0];
    wire [31:0] dw1 = rx_sample[63:32];
    wire [31:0] dw2 = rx_sample[95:64];
    wire [31:0] payload = rx_sample[159:128];
    wire [11:0] offset = dw0[29] ? rx_sample[107:96] : dw2[11:0];
    wire packet = rx_valid_q && rx_sop_q && rx_eop_q && !rx_error_q;
    wire bar_header = packet && bar0_q && dw0[9:0] == 10'd1 &&
                      dw1[7:0] == 8'h0f && offset[2:0] == 0 && !dw0[14];
    wire bar_read = bar_header && (dw0[31:24] == 8'h00 || dw0[31:24] == 8'h20);
    wire bar_write = bar_header && (dw0[31:24] == 8'h40 || dw0[31:24] == 8'h60);
    assign mailbox_address = offset;
    wire bulk_bar = offset >= 12'h400 && offset < 12'h500;
    wire legacy_bar_write = bar_write && !block_legacy_dma;
    assign mailbox_write = bar_write && (offset[11] || bulk_bar) && !reset && link_up && config_valid;
    assign mailbox_writedata = payload;
    wire dma_packet = (state == WRITE_HOST || state == READ_HOST) && bus_master;
    wire busy = state == WRITE_HOST || state == READ_HOST || state == WAIT_READ;
    wire tx_allowed = !reset && link_up && config_valid;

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
    native_sg_writer scatter (
        .clk(clk), .reset(reset || !link_up), .enable(bus_master && config_valid),
        .requester_id(requester_id), .bar_write(legacy_bar_write), .offset(offset), .value(payload),
        .stalled_by_smoke(busy), .tx_issue(sg_issue), .busy(sg_busy), .pending(sg_pending),
        .sop(sg_sop), .eop(sg_eop), .data(sg_data), .empty(sg_empty),
        .status(sg_status), .completed(sg_completed)
    );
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
            12'h148: return 32'h48534731; // HSG1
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
            next_tx_data[159:128] = completion_is_mailbox ?
                                    completion_mailbox_data : completion_local_data;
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

    always_ff @(posedge clk) begin
        if (reset || !link_up) begin
            state <= IDLE;
            host_address <= 0;
            host_pattern <= 0;
            watchdog <= 0;
            completion_pending <= 0;
            completion_requester <= 0;
            completion_tag <= 0;
            completion_address <= 0;
            completion_local_data <= 0;
            completion_mailbox_data <= 0;
            completion_is_mailbox <= 0;
        end else begin
            if (completion_issue)
                completion_pending <= 1'b0;
            if (bar_read && (!completion_pending || completion_issue)) begin
                completion_pending <= 1'b1;
                completion_requester <= dw1[31:16];
                completion_tag <= dw1[15:8];
                completion_address <= offset[6:0];
                completion_local_data <= local_register_data(offset);
                completion_mailbox_data <= mailbox_readdata;
                completion_is_mailbox <= offset[11] || bulk_bar;
            end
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
            end else if (state == WAIT_READ && rx_valid_q && rx_sop_q &&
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
endmodule
