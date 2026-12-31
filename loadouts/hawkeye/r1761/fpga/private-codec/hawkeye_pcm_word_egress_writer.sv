// Ordered 1–4-byte packet words become aligned single-beat AXI writes. Source
// completion records packet status; the terminal length waits for every B.
// Reset is common to the writer and its AXI interface. Cancel drains AXI and
// consumes the source to its terminal while preventing new writes.
module p4v2_hawkeye_pcm_word_egress_writer (
    input logic clk, rst, start_valid,
    output logic start_ready,
    input logic [32:0] output_base,
    input logic cancel,
    input logic byte_valid, byte_last,
    output logic byte_ready,
    input logic [31:0] byte_data,
    input logic [2:0] byte_count,
    input logic source_done,
    input logic [7:0] source_status,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [22:0] done_bytes,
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
    logic [22:0] count;
    logic [4:0] lane;
    logic [5:0] end_lane;
    logic [23:0] next_count;
    logic [32:0] next_line;
    logic [255:0] gathered;
    logic seen_last, sending, commit_pending, aw_sent, w_sent;
    logic [4:0] pending_b;
    logic receive_b, bad_b, send_pair, byte_fire, store_byte, bad_stream, overflow, flush_byte;

    assign lane = count[4:0];
    assign end_lane = {1'b0,lane} + {3'b0,byte_count};
    assign next_count = {1'b0,count} + {21'b0,byte_count};
    assign start_ready = !rst && state == IDLE;
    // Gather into the separate work register during AW/W retirement.
    // A boundary byte commits the entire gathered line to the TX registers.
    assign flush_byte = end_lane == 32 || byte_last;
    assign byte_ready = !rst && state == ACTIVE &&
                        (cancel || fault != 0 || bad_b || seen_last || next_count > 24'h4c0000 ||
                         !flush_byte || (!sending && pending_b < 5'd16));
    assign byte_fire = byte_valid && byte_ready;
    assign bad_stream = byte_fire &&
        (seen_last || lane[1:0] != 0 || byte_count == 0 || byte_count > 4 || (!byte_last && byte_count != 4 && source_status == 0));
    assign overflow = byte_fire && next_count > 24'h4c0000 && !seen_last;
    assign store_byte = byte_fire && !bad_stream && !overflow && !cancel && !bad_b && fault == 0;
    // The gather write and the AXI payload capture are separate. Only
    // commit_pending qualifies gathered as a complete line.
    for (genvar word_index = 0; word_index < 8; word_index++) begin : gather_word
        always_ff @(posedge clk)
            if (store_byte && lane[4:2] == 3'(word_index))
                gathered[32*word_index+:32] <= byte_data;
    end
    always_ff @(posedge clk)
        if (commit_pending)
            wdata <= gathered;

    assign awvalid = !rst && sending && !commit_pending && !aw_sent;
    assign wvalid = !rst && sending && !commit_pending && !w_sent;
    assign bready = !rst && pending_b != 0;
    assign send_pair = sending && !commit_pending &&
                       (aw_sent || awready) && (w_sent || wready);
    assign receive_b = bvalid && bready;
    assign bad_b = receive_b && (bresp != 0 || bid != 3);
    assign done_valid = !rst && state == REPORT;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            sending <= 0;
            commit_pending <= 0;
            pending_b <= 0;
            fault <= 0;
        end else begin
            commit_pending <= 0;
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
                count <= next_count[22:0];
                seen_last <= byte_last;
                if (flush_byte) begin
                    commit_pending <= 1;
                    wstrb <= 32'hffffffff >> (6'd32 - end_lane);
                    awaddr <= next_line;
                    next_line <= next_line + 33'd32;
                    aw_sent <= 0;
                    w_sent <= 0;
                    sending <= 1;
                end
            end
            if (sending && !commit_pending) begin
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
                done_bytes <= fault == 0 && !cancel && source_status == 0 && seen_last ? count : 23'd0;
            end
            if (done_valid && done_ready) state <= IDLE;
        end
    end
endmodule
