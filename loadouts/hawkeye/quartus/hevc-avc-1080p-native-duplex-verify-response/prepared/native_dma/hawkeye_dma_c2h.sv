// Copy an owned, fenced AV1 output to a kernel DMA allocation and post the
// marker last in the same ordering domain. Acknowledge completion only after
// the host observes the marker and consumes the bytes.
module hawkeye_dma_c2h #(
    parameter bit DUAL_SLOT = 0,
    parameter int WATCHDOG_LIMIT = 4096,
    parameter logic [31:0] MAX_RESULT = 32'h004c0000,
    parameter bit READ_BURST = 1
) (
    input logic clk, reset_n, link_up, bus_master, config_valid,
    input logic [15:0] requester_id,
    input logic cmd_valid, lease_granted, lease_bank, lease_slot,
    input logic [31:0] lease_length,
    output logic cmd_ready, lease_held,
    input logic [63:0] cmd_host_base,
    input logic [31:0] cmd_host_span, cmd_marker,
    output logic mem_bank,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response,
    output logic tx_valid, tx_sop, tx_eop,
    input logic tx_issue,
    output logic [1:0] tx_empty,
    output logic [255:0] tx_tlp,
    output logic done_valid, quarantine,
    input logic done_ready,
    output logic [2:0] status
);
    import hawkeye_mem_pkg::*;
    localparam logic [6:0] READ_ID = 7'h7d;
    localparam logic [2:0] OK = 0, BAD_RANGE = 1, OFFLINE = 2, TIMEOUT = 4, DDR_ERROR = 5;
    localparam int WATCH_BITS = $clog2(WATCHDOG_LIMIT + 1);
    typedef enum logic [3:0] {IDLE, VALIDATE, READ, WAIT_DATA, SEND_FIRST, SEND_LAST, MARKER, COMPLETE, QUARANTINE} state_t;
    state_t state;
    logic terminal_pending;
    logic [63:0] next_source, next_dest, marker_address;
    logic [31:0] left, marker;
    logic [32:0] marker_offset;
    logic [31:0] host_span;
    logic basic_range_ok, admitted_online;
    logic [15:0] request_id;
    logic [WATCH_BITS-1:0] watchdog;
    logic [255:0] payload_buffer[4];
    logic [1:0] fill_index, send_index;
    logic [2:0] gathered_beats;
    logic response_pending;
    logic [255:0] response_data;
    logic [6:0] response_id;
    logic [1:0] response_code;
    logic response_last;
    wire [255:0] payload = payload_buffer[send_index];
    wire [2:0] offered_beats = !READ_BURST || left <= 32 ? 3'd1 :
                               left <= 64 ? 3'd2 : left <= 96 ? 3'd3 : 3'd4;
    wire [31:0] bytes_remaining_in_burst = left - {25'd0, fill_index, 5'b0};
    wire expected_read_last = {1'b0, fill_index} + 3'd1 == gathered_beats;
    wire response_good = response_code == 0 && response_id == READ_ID && response_last == expected_read_last;
    wire sent_last_in_burst = {1'b0, send_index} + 3'd1 == gathered_beats;

    wire online = config_valid && link_up && bus_master && request_id == requester_id;
    wire [32:0] transfer_span = marker_offset + 33'd4;
    wire [64:0] host_limit = {1'b0, next_dest} + {32'd0, transfer_span};
    wire range_ok = basic_range_ok && !host_limit[64] && transfer_span <= {1'b0, host_span};
    wire [5:0] chunk_bytes = left < 32 ? left[5:0] : 6'd32;
    wire [3:0] words = 4'((chunk_bytes + 6'd3) >> 2);
    wire [3:0] tail_mask = 4'hf >> (3'd4 - {1'b0, chunk_bytes[1:0]});
    wire [3:0] first_be = words == 1 && chunk_bytes[1:0] != 0 ? tail_mask : 4'hf;
    wire [3:0] last_be = words == 1 ? 4'd0 : chunk_bytes[1:0] == 0 ? 4'hf : tail_mask;
    wire [31:0] header = {8'h60, 20'd0, words};
    wire last_chunk = left == {26'd0, chunk_bytes};
    wire capture_response = mem_request.rready && mem_response.rvalid;

    assign cmd_ready = reset_n && state == IDLE && lease_granted;
    assign lease_held = state != IDLE;
    assign done_valid = terminal_pending;
    assign quarantine = state == QUARANTINE;
    assign tx_valid = online && (state == SEND_FIRST || state == SEND_LAST || state == MARKER);
    // Preserve packet ownership on a link or BME fault until coordinated reset.
    // A consumer must release ownership only on an accepted EOP or reset.
    assign tx_sop = state != SEND_LAST;
    assign tx_eop = state != SEND_FIRST || words <= 4;

    always_comb begin
        mem_request = '0;
        mem_request.arvalid = state == READ;
        mem_request.araddr = next_source;
        mem_request.arid = READ_ID;
        mem_request.arlen = {5'd0, offered_beats - 3'd1};
        mem_request.rready = state == WAIT_DATA && online &&
                             (!response_pending || (response_good && !expected_read_last));
        tx_tlp = '0;
        tx_empty = 0;
        case (state)
            SEND_FIRST: begin
                tx_tlp = {payload[127:0], next_dest[31:0], next_dest[63:32],
                          request_id, 8'd0, last_be, first_be, header};
                if (words <= 2) tx_empty = 1;
            end
            SEND_LAST: begin
                tx_tlp[127:0] = payload[255:128];
                tx_empty = words <= 6 ? 2'd3 : 2'd2;
            end
            MARKER: begin
                tx_tlp = {96'd0, marker, marker_address[31:0], marker_address[63:32],
                          request_id, 8'd0, 8'h0f, 32'h60000001};
                tx_empty = 1;
            end
            default: begin end
        endcase
    end

    always_ff @(posedge clk) if (cmd_valid && cmd_ready) begin
        // Bound the leased length before it can affect terminal status.
        marker_offset <= ({1'b0, lease_length} + 33'd31) & ~33'd31;
        host_span <= cmd_host_span;
        basic_range_ok <= (DUAL_SLOT || !lease_slot) && lease_length != 0 &&
                          lease_length <= MAX_RESULT && cmd_host_base != 0 && cmd_host_base[4:0] == 0;
        admitted_online <= link_up && bus_master && config_valid;
    end

    // Decouple the PCIe-clock return FIFO from byte masking and the burst buffer.
    // A valid nonterminal beat can retire while the next beat enters this register.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n)
            response_pending <= 0;
        else
            response_pending <= capture_response;
    end

    always_ff @(posedge clk) begin
        if (capture_response) begin
            response_data <= mem_response.rdata;
            {response_id, response_code, response_last} <= {mem_response.rid, mem_response.rresp, mem_response.rlast};
        end
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            terminal_pending <= 0;
            status <= OK;
            mem_bank <= 0;
            next_source <= 0;
            next_dest <= 0;
            marker_address <= 0;
            left <= 0;
            marker <= 0;
            request_id <= 0;
            watchdog <= 0;
            fill_index <= 0;
            send_index <= 0;
            gathered_beats <= 0;
        end else begin
            if (terminal_pending && done_ready)
                terminal_pending <= 0;
            if (state == IDLE || state == VALIDATE || (tx_valid && tx_issue) || (mem_request.arvalid && mem_response.arready) ||
                capture_response || response_pending)
                watchdog <= 0;
            else watchdog <= watchdog + 1'b1;
            if ((state == READ || state == WAIT_DATA || state == SEND_FIRST ||
                 state == SEND_LAST || state == MARKER) &&
                (!online || watchdog == WATCH_BITS'(WATCHDOG_LIMIT))) begin
                status <= online ? TIMEOUT : OFFLINE;
                terminal_pending <= 1;
                state <= QUARANTINE;
            end else begin
                case (state)
                    IDLE: if (cmd_valid && cmd_ready) begin
                        mem_bank <= lease_bank;
                        next_source <= (lease_bank ? 64'h40000000 : 64'd0) +
                                       (lease_slot ? 64'h00500000 : 64'd0) + 64'h01000000;
                        next_dest <= cmd_host_base;
                        request_id <= requester_id;
                        left <= lease_length;
                        marker <= cmd_marker;
                        status <= OK;
                        state <= VALIDATE;
                    end
                    VALIDATE: begin
                        marker_address <= next_dest + {31'd0, marker_offset};
                        if (!range_ok || !admitted_online) begin
                            status <= range_ok ? OFFLINE : BAD_RANGE;
                            terminal_pending <= 1;
                            state <= COMPLETE;
                        end else if (!online) begin
                            status <= OFFLINE;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end else state <= READ;
                    end
                    READ: if (mem_response.arready) begin
                        gathered_beats <= offered_beats;
                        fill_index <= 0;
                        send_index <= 0;
                        state <= WAIT_DATA;
                    end
                    WAIT_DATA: if (response_pending) begin
                        if (!response_good) begin
                            status <= DDR_ERROR;
                            terminal_pending <= 1;
                            state <= QUARANTINE;
                        end else begin
                            for (int lane = 0; lane < 32; lane++)
                                payload_buffer[fill_index][lane*8 +: 8] <=
                                    32'(lane) < bytes_remaining_in_burst ? response_data[lane*8 +: 8] : 8'd0;
                            if (expected_read_last)
                                state <= SEND_FIRST;
                            else
                                fill_index <= fill_index + 1'b1;
                        end
                    end
                    SEND_FIRST, SEND_LAST: if (tx_valid && tx_issue) begin
                        if (tx_eop) begin
                            next_source <= next_source + 64'd32;
                            next_dest <= next_dest + 64'd32;
                            left <= left - {26'd0, chunk_bytes};
                            if (last_chunk)
                                state <= MARKER;
                            else if (sent_last_in_burst)
                                state <= READ;
                            else begin
                                send_index <= send_index + 1'b1;
                                state <= SEND_FIRST;
                            end
                        end else state <= SEND_LAST;
                    end
                    MARKER: if (tx_valid && tx_issue) begin
                        terminal_pending <= 1;
                        state <= COMPLETE;
                    end
                    COMPLETE: if (done_ready) state <= IDLE;
                    QUARANTINE: begin end
                    default: state <= QUARANTINE;
                endcase
            end
        end
    end
endmodule
