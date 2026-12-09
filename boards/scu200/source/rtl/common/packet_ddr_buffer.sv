`timescale 1ns/1ps

// Store an access unit in bounded device DDR before publishing it. Abort
// drains any accepted AXI transaction, then returns to command-ready.
module packet_ddr_buffer #(
    parameter int CAPACITY_BEATS = 6144,
    parameter logic [63:0] BASE = 64'h80000000,
    parameter bit SIZE_FROM_LAST = 0,
    parameter int WRITE_BURST_BEATS = 1,
    parameter int READ_BURST_BEATS = 1
) (
    input  logic clk, rst, abort,
    input  logic command_valid,
    output logic command_ready,
    input  logic [31:0] command_tag, command_bytes,
    input  logic [63:0] command_pts,
    input  logic in_valid,
    output logic in_ready,
    input  logic [255:0] in_data,
    input  logic [31:0] in_keep,
    input  logic in_last,
    output logic packet_valid,
    input  logic packet_ready,
    output logic [31:0] packet_tag, packet_bytes,
    output logic [63:0] packet_pts,
    output logic out_valid,
    input  logic out_ready,
    output logic [255:0] out_data,
    output logic [31:0] out_keep,
    output logic out_last,
    output logic completion_valid,
    input  logic completion_ready,
    output logic completion_error,

    output logic arvalid,
    input  logic arready,
    output logic [63:0] araddr,
    output wire [7:0] arlen,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [1:0] rresp,
    input  logic rlast,
    output logic awvalid,
    input  logic awready,
    output logic [63:0] awaddr,
    output wire [7:0] awlen,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output wire wlast,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp
);
    typedef enum logic [3:0] {
        IDLE, INPUT_BEAT, WRITE_ADDR, WRITE_DATA, WRITE_RESP, DRAIN_INPUT,
        OFFER, READ_ADDR, READ_RESP, OUTPUT_BEAT, COMPLETE
    } state_t;
    state_t state;
    logic abort_pending;
    logic [31:0] remaining;
    logic read_failed, write_last;
    logic [255:0] scalar_read_data;
    localparam int READ_INDEX_BITS = READ_BURST_BEATS > 1 ? $clog2(READ_BURST_BEATS) : 1;
    typedef logic [READ_INDEX_BITS-1:0] read_index_t;
    logic [READ_INDEX_BITS:0] receive_index;
    read_index_t output_index;
    logic read_error_pending;
    localparam int READ_OFFSET_WIDTH = $clog2(CAPACITY_BEATS + 1);
    logic [READ_OFFSET_WIDTH-1:0] read_offset;
    wire [8:0] read_burst_words = {1'b0, arlen} + 9'd1;
    assign araddr = BASE + (64'(read_offset) << 5);

    // Retire the AXI address with RLAST, before the packet is drained.
    // Output backpressure and PCIe abort do not enable the address counter.
    always_ff @(posedge clk) begin
        if (state == IDLE)
            read_offset <= 0;
        else if (state == READ_RESP && rvalid && rlast)
            read_offset <= read_offset + READ_OFFSET_WIDTH'(read_burst_words);
    end

    wire [READ_INDEX_BITS-1:0] last_read_index = read_index_t'(arlen);
    // Saturate at the configured burst length before taking the packet tail.
    wire [READ_INDEX_BITS-1:0] packet_read_limit =
        remaining > 32 * (READ_BURST_BEATS - 1) ? '1 :
        read_index_t'(remaining >> 5) - read_index_t'(remaining[4:0] == 0);
    wire [6:0] page_word = araddr[11:5];
    wire [READ_INDEX_BITS-1:0] page_read_limit =
        page_word < 128 - READ_BURST_BEATS ? '1 : ~read_index_t'(page_word);
    wire [READ_INDEX_BITS-1:0] burst_read_limit =
        packet_read_limit < page_read_limit ? packet_read_limit : page_read_limit;
    wire write_flush;
    wire [8:0] burst_words = {1'b0, awlen} + 9'd1;
    wire aborted = abort || abort_pending;
    wire [31:0] mask = remaining >= 32 ? '1 : (32'd1 << remaining[4:0]) - 1;
    wire final_beat = remaining <= 32;
    logic final_burst;
    logic [31:0] tail_keep;
    wire burst_end = {1'b0, output_index} == receive_index;
    wire [5:0] kept_bytes = 6'($countones(in_keep));
    wire valid_variable_beat = in_keep != 0 &&
                               (in_keep & (in_keep+32'd1)) == 0 &&
                               (in_last || (in_keep == '1 && packet_bytes < (CAPACITY_BEATS-1)*32));
    wire valid_input_beat = SIZE_FROM_LAST ? valid_variable_beat :
                                           (in_keep == mask && in_last == final_beat);
    wire stage_beat = in_valid && in_ready && state == INPUT_BEAT && valid_input_beat;

    if (WRITE_BURST_BEATS != 1 && WRITE_BURST_BEATS != 4 &&
        WRITE_BURST_BEATS != 8 && WRITE_BURST_BEATS != 16) begin : invalid_burst
        initial $fatal(1, "packet write burst must be one of 1, 4, 8 or 16 beats");
    end
    if (READ_BURST_BEATS != 1 && READ_BURST_BEATS != 4 &&
        READ_BURST_BEATS != 8 && READ_BURST_BEATS != 16) begin : invalid_read_burst
        initial $fatal(1, "packet read burst must be one of 1, 4, 8 or 16 beats");
    end
    if (BASE[4:0] != 0) begin : invalid_base
        initial $fatal(1, "packet store base must be 32-byte aligned");
    end

    assign command_ready = !rst && !abort && state == IDLE;
    assign in_ready = !rst && !aborted && (state == INPUT_BEAT || state == DRAIN_INPUT);
    assign packet_valid = !rst && !aborted && state == OFFER;
    assign completion_valid = !rst && !aborted && state == COMPLETE;
    assign arvalid = !rst && state == READ_ADDR;
    assign awvalid = !rst && state == WRITE_ADDR;
    assign wvalid = !rst && state == WRITE_DATA;
    assign bready = !rst && state == WRITE_RESP;
    assign rready = !rst && state == READ_RESP;
    // remaining and araddr are held from AR through the complete R burst.
    assign arlen = READ_BURST_BEATS == 1 ? 8'd0 : 8'(burst_read_limit);
    assign out_valid = !rst && !aborted && state == OUTPUT_BEAT;
    // A DDR read failure is a malformed outgoing stream beat. The PCIe
    // mover rejects it and safely fences any host bytes it already wrote.
    assign out_keep = read_failed ? '0 : READ_BURST_BEATS == 1 ? mask : out_last ? tail_keep : '1;
    assign out_last = READ_BURST_BEATS == 1 ? final_beat : final_burst && burst_end;

    if (READ_BURST_BEATS == 1) begin : scalar_read
        assign out_data = scalar_read_data;
    end else begin : burst_read
        logic [255:0] read_words [READ_BURST_BEATS];
        assign out_data = read_words[output_index];
        always_ff @(posedge clk) begin
            if (state == READ_RESP && rvalid && rready && !aborted && !receive_index[READ_INDEX_BITS])
                read_words[read_index_t'(receive_index)] <= rdata;
        end
    end

    if (WRITE_BURST_BEATS == 1) begin : scalar_write
        assign awlen = 8'd0;
        assign wlast = 1'b1;
        assign write_flush = 1'b1;
        always_ff @(posedge clk) if (stage_beat) begin
            wdata <= in_data;
            wstrb <= in_keep;
        end
    end else begin : burst_write
        // Collect a complete burst before offering AW. An abort can cancel
        // an incomplete burst but never truncates an advertised W stream.
        localparam int INDEX_BITS = $clog2(WRITE_BURST_BEATS);
        logic [255:0] staged_data [WRITE_BURST_BEATS];
        logic [31:0] staged_keep [WRITE_BURST_BEATS];
        logic [INDEX_BITS-1:0] collect_index, last_index, send_index;
        wire [6:0] page_word = awaddr[11:5] + 7'(collect_index);
        assign write_flush = in_last || (&collect_index) || (&page_word);
        assign awlen = 8'(last_index);
        assign wlast = send_index == last_index;
        assign wdata = staged_data[send_index];
        assign wstrb = staged_keep[send_index];

        always_ff @(posedge clk) begin
            if (rst || state == IDLE || (bvalid && bready))
                collect_index <= 0;
            else if (stage_beat && !write_flush)
                collect_index <= collect_index + 1'b1;

            if (stage_beat) begin
                staged_data[collect_index] <= in_data;
                staged_keep[collect_index] <= in_keep;
                if (write_flush) begin
                    last_index <= collect_index;
                    send_index <= 0;
                end
            end
            if (wvalid && wready && !wlast)
                send_index <= send_index + 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            abort_pending <= 0;
            completion_error <= 0;
        end else begin
            if (abort && state != IDLE) abort_pending <= 1;
            if (state == IDLE) abort_pending <= 0;

            // Once AXI advertises VALID or begins an operation, retain it
            // until the matching handshake even if PCIe reports an error.
            case (state)
                IDLE: if (command_valid && command_ready) begin
                    packet_tag <= command_tag;
                    packet_pts <= command_pts;
                    packet_bytes <= SIZE_FROM_LAST ? 32'd0 : command_bytes;
                    remaining <= command_bytes;
                    awaddr <= BASE;
                    completion_error <= !SIZE_FROM_LAST &&
                                        (command_bytes == 0 || command_bytes > CAPACITY_BEATS*32);
                    if (!SIZE_FROM_LAST && command_bytes == 0) state <= COMPLETE;
                    else if (!SIZE_FROM_LAST && command_bytes > CAPACITY_BEATS*32) state <= DRAIN_INPUT;
                    else state <= INPUT_BEAT;
                end
                INPUT_BEAT: if (aborted) state <= IDLE;
                else if (in_valid) begin
                    if (!valid_input_beat) begin
                        completion_error <= 1;
                        state <= in_last ? COMPLETE : DRAIN_INPUT;
                    end else begin
                        if (WRITE_BURST_BEATS != 1 && !SIZE_FROM_LAST && !in_last)
                            remaining <= remaining - 32;
                        if (SIZE_FROM_LAST) packet_bytes <= packet_bytes + {26'b0, kept_bytes};
                        if (write_flush) begin
                            write_last <= in_last;
                            state <= WRITE_ADDR;
                        end
                    end
                end
                WRITE_ADDR: if (awready) state <= WRITE_DATA;
                WRITE_DATA: if (wready && wlast) state <= WRITE_RESP;
                WRITE_RESP: if (bvalid) begin
                    if (aborted) state <= IDLE;
                    else if (bresp != 0) begin
                        completion_error <= 1;
                        state <= write_last ? COMPLETE : DRAIN_INPUT;
                    end else if (write_last) begin
                        remaining <= packet_bytes;
                        state <= OFFER;
                    end else begin
                        if (WRITE_BURST_BEATS == 1)
                            remaining <= remaining - 32;
                        awaddr <= awaddr + {50'd0, burst_words, 5'd0};
                        state <= INPUT_BEAT;
                    end
                end
                DRAIN_INPUT: if (aborted) state <= IDLE;
                else if (in_valid && in_last) state <= COMPLETE;
                OFFER: if (aborted) state <= IDLE;
                else if (packet_ready) state <= READ_ADDR;
                READ_ADDR: if (arready) begin
                    receive_index <= 0;
                    read_error_pending <= 0;
                    // Keep the wide remaining count out of the output beat path.
                    final_burst <= remaining <= {18'd0, read_burst_words, 5'd0};
                    tail_keep <= remaining[4:0] == 0 ? '1 : (32'd1 << remaining[4:0]) - 1;
                    state <= READ_RESP;
                end
                READ_RESP: if (rvalid) begin
                    if (READ_BURST_BEATS != 1 && !rlast) begin
                        if (!receive_index[READ_INDEX_BITS])
                            receive_index <= receive_index + 1'b1;
                        if (rresp != 0 || receive_index >= {1'b0, last_read_index})
                            read_error_pending <= 1;
                    end
                    if (rlast) begin
                        if (aborted) state <= IDLE;
                        else begin
                            if (READ_BURST_BEATS == 1)
                                scalar_read_data <= rdata;
                            output_index <= 0;
                            read_failed <= rresp != 0 ||
                                (READ_BURST_BEATS != 1 &&
                                 (read_error_pending || receive_index != {1'b0, last_read_index}));
                            state <= OUTPUT_BEAT;
                        end
                    end
                end
                OUTPUT_BEAT: if (aborted) state <= IDLE;
                else if (out_ready) begin
                    if (read_failed || out_last) begin
                        completion_error <= read_failed;
                        state <= COMPLETE;
                    end else begin
                        remaining <= remaining - 32;
                        if (READ_BURST_BEATS != 1 && {1'b0, output_index} < receive_index)
                            output_index <= output_index + 1'b1;
                        else state <= READ_ADDR;
                    end
                end
                COMPLETE: if (aborted || completion_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
