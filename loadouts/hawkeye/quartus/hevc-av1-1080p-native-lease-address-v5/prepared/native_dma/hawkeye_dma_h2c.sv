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
    output logic read_valid, read_data_offer,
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
    typedef enum logic [2:0] {IDLE, CHECK_DESCRIPTOR, REQUEST, RECEIVE, RECEIVE_DRAIN, STORE, COMPLETE, QUARANTINE} state_t;
    state_t state;
    logic terminal_pending;
    logic descriptor_shape_ok, descriptor_online;
    logic [31:0] descriptor_host_span;
    logic [31:0] padded_left, tail_strobe;
    // Legal source addresses and request lengths count 32-byte lines.
    logic [58:0] next_source_line;
    logic dest_slot;
    logic [16:0] dest_beat;
    logic [15:0] request_id;
    logic [2:0] issued_request_lines;
    logic [3:0] received_halves, packet_halves;
    logic [2:0] write_beats, writes_issued, writes_replied;
    logic last_request;
    logic store_valid;
    logic [255:0] store_data;
    logic [31:0] store_strobe;
    logic address_sent, data_sent, store_failed;
    localparam int MAX_TIMEOUT = COMPLETION_TIMEOUT > STORE_TIMEOUT ? COMPLETION_TIMEOUT : STORE_TIMEOUT;
    localparam int WATCH_BITS = $clog2(MAX_TIMEOUT + 1);
    logic [WATCH_BITS-1:0] request_watchdog, transfer_watchdog;
    wire request_timed_out = request_watchdog == WATCH_BITS'(COMPLETION_TIMEOUT);
    wire completion_timed_out = transfer_watchdog == WATCH_BITS'(COMPLETION_TIMEOUT);
    wire store_timed_out = transfer_watchdog == WATCH_BITS'(STORE_TIMEOUT);
    logic [127:0] payload [0:7];
    logic capture_low, capture_high;
    logic [2:0] captured_index;
    logic [127:0] captured_low, captured_high;

    wire configured_owner = bus_master && config_valid && requester_id == request_id;
    wire online = link_up && configured_owner;
    wire [32:0] padded_length = ({1'b0, cmd_length} + 33'd31) & ~33'd31;
    // A legal logical length cannot overflow the 32-bit rounded count.
    // Check the span and address carry from the registered descriptor.
    wire [59:0] host_end_line = {1'b0, next_source_line} + {33'd0, padded_left[31:5]};
    wire [63:0] request_address = {next_source_line, 5'd0};
    wire command_range_ok = descriptor_shape_ok && !host_end_line[59] && padded_left <= descriptor_host_span;
    // The fixed-size request also stops at 128-byte alignment, hence at 4 KiB.
    wire [8:0] boundary = 9'd128 - {2'd0, next_source_line[1:0], 5'd0};
    wire [8:0] request_bytes = padded_left < {23'd0, boundary} ? padded_left[8:0] : boundary;
    wire [2:0] request_writes = request_bytes[7:5];
    wire [9:0] request_dwords = {3'd0, request_bytes[8:2]};
    wire [7:0] completion_type = rx_tlp[31:24];
    wire [9:0] completion_dwords = rx_tlp[9:0];
    wire [4:0] completion_halves = completion_dwords[6:2];
    // The length used by the accepted TLP was captured at read_issue.
    wire [3:0] issued_request_halves = {issued_request_lines, 1'b0};
    wire [3:0] remaining_halves = issued_request_halves - received_halves;
    // The request address stays fixed until every DDR write has retired.
    // The number of accepted 16-byte halves already carries the lower address.
    wire [2:0] expected_completion_index = {next_source_line[1:0], 1'b0} + received_halves[2:0];
    wire rx_completion = rx_valid && (packet_halves != 0 ||
                         (rx_sop && (completion_type == 8'h4a || completion_type == 8'h0a)));
    wire rx_header_ok = rx_sop && !rx_eop && !rx_error && completion_type == 8'h4a &&
                        !rx_tlp[14] && rx_tlp[47:44] == 0 &&
                        rx_tlp[43:32] == {4'd0, remaining_halves, 4'd0} &&
                        rx_tlp[95:80] == request_id && rx_tlp[79:72] == DMA_TAG &&
                        rx_tlp[70:68] == expected_completion_index && rx_tlp[67:64] == 0 &&
                        completion_dwords[9:7] == 0 && completion_dwords[2:0] == 0 &&
                        completion_dwords != 0 && completion_halves <= {1'b0, remaining_halves};
    wire [3:0] continuation = packet_halves == 1 ? 4'd1 : 4'd2;
    wire [3:0] new_halves = received_halves + continuation;
    // Evaluate beat shape independently from abort/admission control. The
    // RECEIVE branch already checks state, link/config and timeout before
    // it acts on either shape. Data capture retains all the same checks.
    wire receive_header_shape = packet_halves == 0 && rx_header_ok;
    wire receive_body_shape = packet_halves != 0 && !rx_sop && !rx_error &&
                              rx_eop == (packet_halves <= 2);
    wire receive_now = state == RECEIVE && online && !completion_timed_out && rx_completion;
    wire receive_header = receive_now && receive_header_shape;
    wire receive_body = receive_now && receive_body_shape;
    wire prepare_store = state == STORE && !store_valid && writes_issued < write_beats;
    wire writing = state == STORE && store_valid;
    wire accepted_address = address_sent || (mem_request.awvalid && mem_response.awready);
    wire accepted_data = data_sent || (mem_request.wvalid && mem_response.wready);
    wire retired_write = mem_request.bready && mem_response.bvalid;
    wire response_error = mem_response.bresp != 0;

    assign cmd_ready = reset_n && state == IDLE && slot_granted;
    assign slot_held = state != IDLE;
    assign read_data_offer = state == REQUEST && configured_owner && !request_timed_out;
    assign read_valid = link_up && read_data_offer;
    assign read_tlp = {128'd0, request_address[31:0], request_address[63:32],
                       request_id, DMA_TAG, 8'hff, 8'h20, 14'd0, request_dwords};
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE;

    // Each timeout starts with a zero counter as the corresponding phase
    // begins. RECEIVE_DRAIN separates RECEIVE from STORE. Keep readiness and
    // link/configuration checks on transfer control, outside the counter resets.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            request_watchdog <= 0;
            transfer_watchdog <= 0;
        end else begin
            request_watchdog <= state == REQUEST ? request_watchdog + 1'b1 : '0;
            transfer_watchdog <= state == RECEIVE || state == STORE ? transfer_watchdog + 1'b1 : '0;
        end
    end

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

    // Completion validation drives only these local registers. The following
    // cycle commits the indexed payload, even on back-to-back RX beats.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            capture_low <= 0;
            capture_high <= 0;
        end else begin
            capture_low <= receive_header || receive_body;
            capture_high <= receive_body && continuation == 2;
        end
    end

    always_ff @(posedge clk) begin
        captured_index <= received_halves[2:0];
        captured_low <= receive_header ? rx_tlp[255:128] : rx_tlp[127:0];
        captured_high <= rx_tlp[255:128];
        if (capture_low)
            payload[captured_index] <= captured_low;
        if (capture_high)
            payload[captured_index + 3'd1] <= captured_high;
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
            descriptor_shape_ok <= 0;
            descriptor_online <= 0;
            descriptor_host_span <= 0;
            status <= OK;
            mem_bank <= 0;
            next_source_line <= 0;
            dest_slot <= 0;
            dest_beat <= 0;
            request_id <= 0;
            issued_request_lines <= 0;
            padded_left <= 0;
            tail_strobe <= 0;
            received_halves <= 0;
            packet_halves <= 0;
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
                    next_source_line <= cmd_host_base[63:5];
                    dest_slot <= cmd_slot;
                    dest_beat <= 0;
                    request_id <= requester_id;
                    padded_left <= padded_length[31:0];
                    descriptor_host_span <= cmd_host_span;
                    descriptor_shape_ok <= (DUAL_SLOT || !cmd_slot) && cmd_host_base != 0 &&
                                            cmd_host_base[4:0] == 0 && cmd_length != 0 && cmd_length <= MAX_PACKET;
                    descriptor_online <= link_up && bus_master && config_valid;
                    for (int lane = 0; lane < 32; lane++)
                        tail_strobe[lane] <= cmd_length[4:0] == 0 || 5'(lane) < cmd_length[4:0];
                    status <= OK;
                    state <= CHECK_DESCRIPTOR;
                end
                CHECK_DESCRIPTOR: begin
                    if (!command_range_ok || !descriptor_online || !online) begin
                        status <= command_range_ok ? OFFLINE : BAD_RANGE;
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end else state <= REQUEST;
                end
                REQUEST: if (!online || request_timed_out) begin
                    status <= online ? TIMEOUT : OFFLINE;
                    terminal_pending <= 1;
                    state <= COMPLETE;
                end else if (read_issue) begin
                    received_halves <= 0;
                    packet_halves <= 0;
                    write_beats <= request_writes;
                    issued_request_lines <= request_writes;
                    last_request <= padded_left == {23'd0, request_bytes};
                    state <= RECEIVE;
                end
                RECEIVE: begin
                    if (!online || completion_timed_out) begin
                        status <= online ? TIMEOUT : OFFLINE;
                        terminal_pending <= 1;
                        state <= QUARANTINE;
                    end else if (rx_completion) begin
                        if (receive_header_shape) begin
                            received_halves <= received_halves + 1'b1;
                            packet_halves <= completion_halves[3:0] - 1'b1;
                        end else if (receive_body_shape) begin
                            received_halves <= new_halves;
                            packet_halves <= packet_halves - continuation;
                            if (new_halves == issued_request_halves) begin
                                writes_issued <= 0;
                                writes_replied <= 0;
                                store_valid <= 0;
                                address_sent <= 0;
                                data_sent <= 0;
                                store_failed <= 0;
                                state <= RECEIVE_DRAIN;
                            end
                        end else begin
                            status <= BAD_COMPLETION;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end
                    end
                end
                // Commit the final queued half before prepare_store can read it.
                RECEIVE_DRAIN: state <= STORE;
                STORE: begin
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
                    if (store_timed_out || (retired_write && mem_response.bid != WRITE_ID)) begin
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
                                next_source_line <= next_source_line + {56'd0, issued_request_lines};
                                padded_left <= padded_left - {24'd0, issued_request_lines, 5'd0};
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
