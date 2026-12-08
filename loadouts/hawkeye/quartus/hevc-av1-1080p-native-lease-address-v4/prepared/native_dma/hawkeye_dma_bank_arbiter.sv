// Same-DDR-clock arbitration for the V6 request type. Downstream ID zero
// selects codec/PIO and ID one selects native DMA. Each client retains its
// own upstream IDs, in the order required for a single downstream AXI ID.
module hawkeye_dma_bank_arbiter #(
    parameter int READ_DEPTH = 16,
    parameter int WRITE_DEPTH = 8
) (
    input logic clk, reset_n,
    input hawkeye_mem_pkg::mem_request_t base_request, upload_request, download_request,
    output hawkeye_mem_pkg::mem_response_t base_response, upload_response, download_response,
    output hawkeye_mem_pkg::mem_request_t memory_request,
    input hawkeye_mem_pkg::mem_response_t memory_response,
    output logic idle, protocol_fault
);
    localparam int READ_INDEX = READ_DEPTH > 1 ? $clog2(READ_DEPTH) : 1;
    localparam int WRITE_INDEX = WRITE_DEPTH > 1 ? $clog2(WRITE_DEPTH) : 1;
    localparam int READ_COUNT = $clog2(READ_DEPTH + 1);
    localparam int WRITE_COUNT = $clog2(WRITE_DEPTH + 1);

    logic read_locked, read_grant, prefer_dma_read;
    logic write_locked, write_grant, prefer_dma_write;
    logic aw_sent, w_sent;
    logic [6:0] saved_awid;
    logic [READ_INDEX-1:0] read_head [2], read_tail [2];
    logic [WRITE_INDEX-1:0] write_head [2], write_tail [2];
    logic [READ_COUNT-1:0] read_count [2];
    logic [WRITE_COUNT-1:0] write_count [2];
    logic [6:0] read_ids [2][READ_DEPTH], write_ids [2][WRITE_DEPTH];
    logic [7:0] read_lengths [2][READ_DEPTH];
    logic [6:0] first_read_id [2];
    logic [7:0] first_read_remaining [2];
    wire [1:0] read_room, write_room;

    wire [1:0] read_known, route_read, accept_read;
    wire [1:0] upstream_read_ready = {download_request.rready, base_request.rready};
    wire returned_write = memory_response.bid[0];
    wire write_known = memory_response.bid[6:1] == 0 && write_count[returned_write] != 0;
    wire route_b = reset_n && memory_response.bvalid && write_known;
    wire accept_b = route_b && (returned_write ? upload_request.bready : base_request.bready);
    wire response_fault = (memory_response.rvalid && !(|read_known)) || (memory_response.bvalid && !write_known);
    wire accept_new = !protocol_fault && !response_fault;

    wire base_read = base_request.arvalid && read_room[0];
    wire dma_read = download_request.arvalid && read_room[1];
    wire base_write = (base_request.awvalid || base_request.wvalid) && write_room[0];
    wire dma_write = (upload_request.awvalid || upload_request.wvalid) && write_room[1];
    wire read_owner = read_locked ? read_grant : dma_read && (!base_read || prefer_dma_read);
    wire write_owner = write_locked ? write_grant : dma_write && (!base_write || prefer_dma_write);
    wire [6:0] original_arid = read_owner ? download_request.arid : base_request.arid;
    wire [7:0] selected_arlen = read_owner ? download_request.arlen : base_request.arlen;
    wire [6:0] original_awid = write_owner ? upload_request.awid : base_request.awid;
    wire allow_read = reset_n && (read_locked || (accept_new && (base_read || dma_read)));
    wire allow_write = reset_n && (write_locked || (accept_new && (base_write || dma_write)));
    wire arvalid = allow_read && (read_owner ? download_request.arvalid : base_request.arvalid);
    wire awvalid = allow_write && (write_owner ? upload_request.awvalid : base_request.awvalid) && !aw_sent;
    wire wvalid = allow_write && (write_owner ? upload_request.wvalid : base_request.wvalid) && !w_sent;
    wire take_ar = arvalid && memory_response.arready;
    wire take_aw = awvalid && memory_response.awready;
    wire take_w = wvalid && memory_response.wready;
    wire take_write = (aw_sent || take_aw) && (w_sent || take_w);

    assign idle = reset_n && accept_new && !allow_read && !allow_write &&
                  read_count[0] == 0 && read_count[1] == 0 && write_count[0] == 0 && write_count[1] == 0;

    always_comb begin
        memory_request = '0;
        memory_request.arvalid = arvalid;
        memory_request.araddr = read_owner ? download_request.araddr : base_request.araddr;
        memory_request.arlen = selected_arlen;
        memory_request.arid = {6'd0, read_owner};
        memory_request.awvalid = awvalid;
        memory_request.awaddr = write_owner ? upload_request.awaddr : base_request.awaddr;
        memory_request.awid = {6'd0, write_owner};
        memory_request.wvalid = wvalid;
        memory_request.wdata = write_owner ? upload_request.wdata : base_request.wdata;
        memory_request.wstrb = write_owner ? upload_request.wstrb : base_request.wstrb;
        memory_request.rready = |accept_read;
        memory_request.bready = accept_b;

        base_response = '0;
        upload_response = '0;
        download_response = '0;
        base_response.arready = allow_read && !read_owner && memory_response.arready;
        download_response.arready = allow_read && read_owner && memory_response.arready;
        base_response.awready = allow_write && !write_owner && !aw_sent && memory_response.awready;
        upload_response.awready = allow_write && write_owner && !aw_sent && memory_response.awready;
        base_response.wready = allow_write && !write_owner && !w_sent && memory_response.wready;
        upload_response.wready = allow_write && write_owner && !w_sent && memory_response.wready;
        if (route_read[1]) begin
            download_response.rvalid = 1;
            download_response.rlast = memory_response.rlast;
            download_response.rresp = memory_response.rresp;
            download_response.rid = first_read_id[1];
            download_response.rdata = memory_response.rdata;
        end
        if (route_read[0]) begin
            base_response.rvalid = 1;
            base_response.rlast = memory_response.rlast;
            base_response.rresp = memory_response.rresp;
            base_response.rid = first_read_id[0];
            base_response.rdata = memory_response.rdata;
        end
        if (route_b) begin
            if (returned_write) begin
                upload_response.bvalid = 1;
                upload_response.bresp = memory_response.bresp;
                upload_response.bid = write_ids[1][write_head[1]];
            end else begin
                base_response.bvalid = 1;
                base_response.bresp = memory_response.bresp;
                base_response.bid = write_ids[0][write_head[0]];
            end
        end
    end

    // As in prores_memory_arbiter, each command channel holds its grant
    // during a stall. In particular, neither AW nor W can change client
    // after either half has been presented.
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            read_locked <= 0;
            read_grant <= 0;
            prefer_dma_read <= 0;
            write_locked <= 0;
            write_grant <= 0;
            prefer_dma_write <= 0;
            aw_sent <= 0;
            w_sent <= 0;
            saved_awid <= 0;
            protocol_fault <= 0;
        end else begin
            if (response_fault) protocol_fault <= 1;
            if (arvalid) begin
                read_locked <= !take_ar;
                read_grant <= read_owner;
                if (take_ar) prefer_dma_read <= !read_owner;
            end
            if (take_write) begin
                write_locked <= 0;
                aw_sent <= 0;
                w_sent <= 0;
                prefer_dma_write <= !write_owner;
            end else if (awvalid || wvalid) begin
                write_locked <= 1;
                write_grant <= write_owner;
                aw_sent <= aw_sent || take_aw;
                w_sent <= w_sent || take_w;
                if (take_aw) saved_awid <= original_awid;
            end
        end
    end

    for (genvar client = 0; client < 2; client++) begin : credits
        wire enqueue_read = take_ar && read_owner == 1'(client);
        wire dequeue_read = accept_read[client] && memory_response.rlast;
        wire enqueue_write = take_write && write_owner == 1'(client);
        wire dequeue_write = accept_b && returned_write == 1'(client);
        wire advance_beat = accept_read[client] && !memory_response.rlast;
        wire [READ_INDEX-1:0] next_read_head =
            read_head[client] == READ_INDEX'(READ_DEPTH-1) ? '0 : read_head[client] + 1'b1;

        // Each client's RLAST check controls only its own retirement.
        wire expected_last = first_read_remaining[client] == 0;
        assign read_known[client] = memory_response.rid == 7'(client) && read_count[client] != 0 &&
                                    memory_response.rlast == expected_last;
        assign route_read[client] = reset_n && memory_response.rvalid && read_known[client];
        assign accept_read[client] = route_read[client] && upstream_read_ready[client];

        assign read_room[client] = read_count[client] != READ_COUNT'(READ_DEPTH) || dequeue_read;
        // Reuse a returned write credit after retirement. This breaks the
        // EMIF response-to-write-admission path when the queue is full.
        assign write_room[client] = write_count[client] != WRITE_COUNT'(WRITE_DEPTH);

        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) begin
                read_head[client] <= 0;
                read_tail[client] <= 0;
                read_count[client] <= 0;
                first_read_id[client] <= 0;
                first_read_remaining[client] <= 0;
                write_head[client] <= 0;
                write_tail[client] <= 0;
                write_count[client] <= 0;
            end else begin
                if (enqueue_read) begin
                    read_ids[client][read_tail[client]] <= original_arid;
                    read_lengths[client][read_tail[client]] <= selected_arlen;
                    read_tail[client] <= read_tail[client] == READ_INDEX'(READ_DEPTH-1) ? '0 : read_tail[client] + 1'b1;
                end
                // Only the head burst consumes R beats. Cache its metadata
                // so the live response does not read the command RAM.
                if (enqueue_read && (read_count[client] == 0 || (dequeue_read && read_count[client] == 1))) begin
                    first_read_id[client] <= original_arid;
                    first_read_remaining[client] <= selected_arlen;
                end else if (dequeue_read && read_count[client] > 1) begin
                    first_read_id[client] <= read_ids[client][next_read_head];
                    first_read_remaining[client] <= read_lengths[client][next_read_head];
                end else if (advance_beat) begin
                    first_read_remaining[client] <= first_read_remaining[client] - 1'b1;
                end
                if (dequeue_read)
                    read_head[client] <= next_read_head;
                if (enqueue_write) begin
                    write_ids[client][write_tail[client]] <= aw_sent ? saved_awid : original_awid;
                    write_tail[client] <= write_tail[client] == WRITE_INDEX'(WRITE_DEPTH-1) ? '0 : write_tail[client] + 1'b1;
                end
                if (dequeue_write)
                    write_head[client] <= write_head[client] == WRITE_INDEX'(WRITE_DEPTH-1) ? '0 : write_head[client] + 1'b1;
                case ({enqueue_read, dequeue_read})
                    2'b10: read_count[client] <= read_count[client] + 1'b1;
                    2'b01: read_count[client] <= read_count[client] - 1'b1;
                    default: ;
                endcase
                case ({enqueue_write, dequeue_write})
                    2'b10: write_count[client] <= write_count[client] + 1'b1;
                    2'b01: write_count[client] <= write_count[client] - 1'b1;
                    default: ;
                endcase
            end
        end
    end
endmodule
