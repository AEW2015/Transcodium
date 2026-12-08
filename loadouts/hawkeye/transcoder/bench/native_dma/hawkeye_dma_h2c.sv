// One bounded HawkEye H2C upload through the native Avalon-ST TLP interface.
// A static slot grant excludes codec, PR and PIO traffic for the entire upload.
module hawkeye_dma_h2c #(
    parameter bit DUAL_SLOT = 0,
    parameter int COMPLETION_TIMEOUT = 4096,
    parameter int STORE_TIMEOUT = 4096
) (
    input logic clk, reset_n, link_up, bus_master, config_valid,
    input logic [15:0] requester_id,
    input logic cmd_valid, slot_granted,
    output logic cmd_ready, slot_held,
    input logic cmd_bank, cmd_slot,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_length,
    output logic read_valid,
    input logic read_issue,
    output logic [255:0] read_tlp,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    output logic mem_bank,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response,
    output logic done_valid, quarantine,
    input logic done_ready,
    output logic [2:0] status
);
    import hawkeye_mem_pkg::*;
    localparam logic [31:0] MAX_PACKET = 32'h003fff80;
    // Legacy readback uses tag zero. Tag 30 works with five-bit tags enabled.
    localparam logic [7:0] DMA_TAG = 8'h1e;
    localparam logic [6:0] WRITE_ID = 7'h7e;
    localparam logic [2:0] OK = 0, BAD_RANGE = 1, OFFLINE = 2,
                           BAD_COMPLETION = 3, TIMEOUT = 4, DDR_ERROR = 5;
    typedef enum logic [2:0] {IDLE, REQUEST, RECEIVE, STORE, COMPLETE, QUARANTINE} state_t;
    state_t state;
    logic terminal_pending;
    logic [31:0] padded_left, tail_strobe;
    logic [63:0] next_source;
    logic dest_slot;
    logic [16:0] dest_beat;
    logic [15:0] request_id;
    logic [3:0] received_halves, packet_halves;
    logic [2:0] write_beats, writes_issued, writes_replied;
    logic last_request;
    logic store_valid;
    logic [255:0] store_data;
    logic [31:0] store_strobe;
    logic address_sent, data_sent, store_failed;
    localparam int MAX_TIMEOUT = COMPLETION_TIMEOUT > STORE_TIMEOUT ? COMPLETION_TIMEOUT : STORE_TIMEOUT;
    localparam int WATCH_BITS = $clog2(MAX_TIMEOUT + 1);
    logic [WATCH_BITS-1:0] watchdog;
    logic [127:0] payload [0:7];

    wire online = link_up && bus_master && config_valid && requester_id == request_id;
    wire [32:0] padded_length = ({1'b0, cmd_length} + 33'd31) & ~33'd31;
    wire [64:0] host_end = {1'b0, cmd_host_base} + {32'd0, padded_length};
    wire command_range_ok = (DUAL_SLOT || !cmd_slot) && cmd_host_base != 0 &&
                            cmd_host_base[4:0] == 0 && !host_end[64] &&
                            cmd_length != 0 && cmd_length <= MAX_PACKET &&
                            padded_length <= {1'b0, cmd_host_span};
    // The fixed-size request also stops at 128-byte alignment, hence at 4 KiB.
    wire [8:0] boundary = 9'd128 - {2'd0, next_source[6:0]};
    wire [8:0] request_bytes = padded_left < {23'd0, boundary} ? padded_left[8:0] : boundary;
    wire [3:0] request_halves = request_bytes[7:4];
    wire [2:0] request_writes = request_bytes[7:5];
    wire [9:0] request_dwords = {3'd0, request_bytes[8:2]};
    wire [7:0] completion_type = rx_tlp[31:24];
    wire [9:0] completion_dwords = rx_tlp[9:0];
    wire [4:0] completion_halves = completion_dwords[6:2];
    wire [3:0] remaining_halves = request_halves - received_halves;
    wire [6:0] lower_address = next_source[6:0] + {received_halves[2:0], 4'd0};
    wire rx_completion = rx_valid && (packet_halves != 0 ||
                         (rx_sop && (completion_type == 8'h4a || completion_type == 8'h0a)));
    wire rx_header_ok = rx_sop && !rx_eop && !rx_error && completion_type == 8'h4a &&
                        !rx_tlp[14] && rx_tlp[47:44] == 0 &&
                        rx_tlp[43:32] == {4'd0, remaining_halves, 4'd0} &&
                        rx_tlp[95:80] == request_id && rx_tlp[79:72] == DMA_TAG &&
                        rx_tlp[70:64] == lower_address &&
                        completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 &&
                        completion_dwords != 0 && completion_halves <= {1'b0, remaining_halves};
    wire [3:0] continuation = packet_halves == 1 ? 4'd1 : 4'd2;
    wire [3:0] new_halves = received_halves + continuation;
    wire prepare_store = state == STORE && !store_valid && writes_issued < write_beats;
    wire writing = state == STORE && store_valid;
    wire accepted_address = address_sent || (mem_request.awvalid && mem_response.awready);
    wire accepted_data = data_sent || (mem_request.wvalid && mem_response.wready);
    wire retired_write = mem_request.bready && mem_response.bvalid;
    wire response_error = mem_response.bresp != 0;

    assign cmd_ready = reset_n && state == IDLE && slot_granted;
    assign slot_held = state != IDLE;
    assign read_valid = state == REQUEST && online && watchdog != WATCH_BITS'(COMPLETION_TIMEOUT);
    assign read_tlp = {128'd0, next_source[31:0], next_source[63:32],
                       request_id, DMA_TAG, 8'hff, 8'h20, 14'd0, request_dwords};
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE;

    always_comb begin
        mem_request = '0;
        mem_request.awvalid = writing && !address_sent;
        mem_request.awaddr = {33'd0, mem_bank, 7'd0, dest_slot, dest_beat, 5'd0};
        mem_request.awid = WRITE_ID;
        mem_request.wvalid = writing && !data_sent;
        mem_request.wdata = store_data;
        mem_request.bready = state == STORE && writes_replied < writes_issued;
        mem_request.wstrb = store_strobe;
    end

    // Freeze each paired write before driving the PCIe-clock CDC FIFO.
    // Its valid bit gates these registers through reset and quarantine.
    always_ff @(posedge clk) begin
        if (prepare_store) begin
            store_data <= {payload[{writes_issued[1:0], 1'b1}], payload[{writes_issued[1:0], 1'b0}]};
            store_strobe <= last_request && writes_issued + 3'd1 == write_beats ? tail_strobe : '1;
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            terminal_pending <= 0;
            status <= OK;
            mem_bank <= 0;
            next_source <= 0;
            dest_slot <= 0;
            dest_beat <= 0;
            request_id <= 0;
            padded_left <= 0;
            tail_strobe <= 0;
            received_halves <= 0;
            packet_halves <= 0;
            watchdog <= 0;
            write_beats <= 0;
            writes_issued <= 0;
            writes_replied <= 0;
            last_request <= 0;
            store_valid <= 0;
            address_sent <= 0;
            data_sent <= 0;
            store_failed <= 0;
        end else begin
            if (terminal_pending && done_ready)
                terminal_pending <= 0;
            case (state)
                IDLE: if (cmd_valid && cmd_ready) begin
                    mem_bank <= cmd_bank;
                    next_source <= cmd_host_base;
                    dest_slot <= cmd_slot;
                    dest_beat <= 0;
                    request_id <= requester_id;
                    padded_left <= padded_length[31:0];
                    for (int lane = 0; lane < 32; lane++)
                        tail_strobe[lane] <= cmd_length[4:0] == 0 || 5'(lane) < cmd_length[4:0];
                    watchdog <= 0;
                    status <= OK;
                    if (!command_range_ok || !link_up || !bus_master || !config_valid) begin
                        status <= command_range_ok ? OFFLINE : BAD_RANGE;
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end else state <= REQUEST;
                end
                REQUEST: if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin
                    status <= online ? TIMEOUT : OFFLINE;
                    terminal_pending <= 1;
                    state <= COMPLETE;
                end else if (read_issue) begin
                    received_halves <= 0;
                    packet_halves <= 0;
                    watchdog <= 0;
                    write_beats <= request_writes;
                    last_request <= padded_left == {23'd0, request_bytes};
                    state <= RECEIVE;
                end else watchdog <= watchdog + 1'b1;
                RECEIVE: begin
                    watchdog <= watchdog + 1'b1;
                    if (!online || watchdog == WATCH_BITS'(COMPLETION_TIMEOUT)) begin
                        status <= online ? TIMEOUT : OFFLINE;
                        terminal_pending <= 1;
                        state <= QUARANTINE;
                    end else if (rx_completion) begin
                        if (packet_halves == 0 && rx_header_ok) begin
                            payload[received_halves[2:0]] <= rx_tlp[255:128];
                            received_halves <= received_halves + 1'b1;
                            packet_halves <= completion_halves[3:0] - 1'b1;
                        end else if (packet_halves != 0 && !rx_sop && !rx_error &&
                                     rx_eop == (packet_halves <= 2)) begin
                            payload[received_halves[2:0]] <= rx_tlp[127:0];
                            if (continuation == 2)
                                payload[received_halves[2:0] + 3'd1] <= rx_tlp[255:128];
                            received_halves <= new_halves;
                            packet_halves <= packet_halves - continuation;
                            if (new_halves == request_halves) begin
                                watchdog <= 0;
                                writes_issued <= 0;
                                writes_replied <= 0;
                                store_valid <= 0;
                                address_sent <= 0;
                                data_sent <= 0;
                                store_failed <= 0;
                                state <= STORE;
                            end
                        end else begin
                            status <= BAD_COMPLETION;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end
                    end
                end
                STORE: begin
                    watchdog <= watchdog + 1'b1;
                    address_sent <= accepted_address;
                    data_sent <= accepted_data;
                    if (prepare_store)
                        store_valid <= 1;
                    if (writing && accepted_address && accepted_data) begin
                        store_valid <= 0;
                        dest_beat <= dest_beat + 1'b1;
                        writes_issued <= writes_issued + 1'b1;
                        address_sent <= 0;
                        data_sent <= 0;
                    end
                    if (!online || (retired_write && response_error))
                        store_failed <= 1;
                    if (watchdog == WATCH_BITS'(STORE_TIMEOUT) || (retired_write && mem_response.bid != WRITE_ID)) begin
                        status <= retired_write && mem_response.bid != WRITE_ID ? DDR_ERROR : TIMEOUT;
                        terminal_pending <= 1;
                        state <= QUARANTINE;
                    end else if (retired_write) begin
                        writes_replied <= writes_replied + 1'b1;
                        if (writes_replied + 3'd1 == write_beats) begin
                            if (store_failed || !online || response_error || last_request) begin
                                status <= store_failed || !online || response_error ? DDR_ERROR : OK;
                                terminal_pending <= 1;
                                state <= COMPLETE;
                            end else begin
                                next_source <= next_source + {55'd0, request_bytes};
                                padded_left <= padded_left - {23'd0, request_bytes};
                                watchdog <= 0;
                                state <= REQUEST;
                            end
                        end
                    end
                end
                COMPLETE: if (done_ready) state <= IDLE;
                // An uncertain PCIe completion makes this tag unsafe to reuse.
                QUARANTINE: begin end
                default: state <= QUARANTINE;
            endcase
        end
    end
endmodule
