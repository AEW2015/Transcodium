// An ordered AV1 byte stream becomes aligned single-beat AXI writes. Source
// completion records packet status; the terminal length waits for every B.
// Reset is common to the writer and its AXI interface. Cancel drains AXI and
// consumes the source to its terminal while preventing new writes.
module geometry_egress_writer #(
    parameter int WORD_BYTES = 1,
    parameter int CAPACITY = 8 * 1024 * 1024
) (
    input logic clk, rst, start_valid,
    output logic start_ready,
    input logic [32:0] output_base,
    input logic cancel,
    input logic byte_valid, byte_last,
    output logic byte_ready,
    input logic [WORD_BYTES*8-1:0] byte_data,
    input logic source_done,
    input logic [7:0] source_status,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [23:0] done_bytes,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid
);
    localparam logic [7:0] BAD_PACKET=8'he1, BAD_WRITE=8'he2, CANCELED=8'he3, TOO_LONG=8'he4;
    typedef enum logic [1:0] {IDLE, ACTIVE, REPORT} state_t;
    state_t state;
    logic [7:0] fault;
    logic [23:0] count;
    logic [4:0] lane, last_lane;
    initial if (!(WORD_BYTES inside {1, 8}) || CAPACITY < WORD_BYTES ||
                CAPACITY % WORD_BYTES != 0 || CAPACITY >= (1 << 24))
        $error("Invalid geometry egress transfer shape");
    logic [32:0] next_line;
    logic [255:0] gathered, merged;
    logic seen_last, sending, aw_sent, w_sent;
    logic [2:0] pending_b;
    logic receive_b, bad_b, send_pair, byte_fire, store_byte, bad_stream, overflow;

    assign lane = count[4:0];
    assign last_lane = lane + 5'(WORD_BYTES - 1);
    assign start_ready = !rst && state == IDLE;
    assign byte_ready = !rst && state == ACTIVE &&
                        (cancel || fault != 0 || bad_b || seen_last || count == 24'(CAPACITY) || (!sending && pending_b < 4));
    assign byte_fire = byte_valid && byte_ready;
    assign bad_stream = byte_fire && seen_last;
    assign overflow = byte_fire && count == 24'(CAPACITY) && !seen_last;
    assign store_byte = byte_fire && !bad_stream && !overflow && !cancel && !bad_b && fault == 0;
    always_comb begin
        merged = gathered;
        merged[lane*8+:WORD_BYTES*8] = byte_data;
    end
    assign awvalid = !rst && sending && !aw_sent;
    assign wvalid = !rst && sending && !w_sent;
    assign bready = !rst && pending_b != 0;
    assign send_pair = sending && (aw_sent || awready) && (w_sent || wready);
    assign receive_b = bvalid && bready;
    assign bad_b = receive_b && (bresp != 0 || bid != 3);
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            sending <= 0;
            pending_b <= 0;
            fault <= 0;
        end else begin
            if (start_valid && start_ready) begin
                state <= ACTIVE;
                next_line <= output_base;
                count <= 0;
                seen_last <= 0;
                fault <= 0;
            end
            if (state == ACTIVE && fault == 0) begin
                if (bad_b) fault <= BAD_WRITE;
                else if (cancel) fault <= CANCELED;
                else if (bad_stream) fault <= BAD_PACKET;
                else if (overflow) fault <= TOO_LONG;
            end
            if (store_byte) begin
                count <= count + 24'(WORD_BYTES);
                gathered <= merged;
                seen_last <= byte_last;
                if (last_lane == 31 || byte_last) begin
                    wdata <= merged;
                    wstrb <= 32'hffffffff >> (5'd31 - last_lane);
                    awaddr <= next_line;
                    next_line <= next_line + 33'd32;
                    aw_sent <= 0;
                    w_sent <= 0;
                    sending <= 1;
                end
            end else if (sending) begin
                if (awready) aw_sent <= 1;
                if (wready) w_sent <= 1;
                if (send_pair) sending <= 0;
            end
            case ({send_pair,receive_b})
                2'b10: pending_b <= pending_b + 1'b1;
                2'b01: pending_b <= pending_b - 1'b1;
                default: ;
            endcase
            if (state == ACTIVE && source_done && !byte_valid && !sending && pending_b == 0) begin
                state <= REPORT;
                done_status <= fault != 0 ? fault : cancel ? CANCELED : source_status != 0 ? source_status :
                               !seen_last || count == 0 ? BAD_PACKET : 8'd0;
                done_bytes <= fault == 0 && !cancel && source_status == 0 && seen_last ? count : 24'd0;
            end
            if (done_valid && done_ready) state <= IDLE;
        end
    end
endmodule
