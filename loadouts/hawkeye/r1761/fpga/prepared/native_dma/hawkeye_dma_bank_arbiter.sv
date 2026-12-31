// Same-DDR-clock arbitration for the V6 request type. Downstream ID zero
// selects codec/PIO and ID one selects native DMA. Each client retains its
// own upstream IDs, in the order required for a single downstream AXI ID.
module hawkeye_dma_bank_arbiter #(
    parameter int READ_DEPTH = 16,
    parameter int WRITE_DEPTH = 8,
    parameter bit REGISTER_BASE_READ_OUTPUT = 1'b0,
    parameter bit CACHE_DIRECT_READ_ID = 1'b0,
    parameter bit REGISTERED_WRITE_ROOM = 1'b0
) (
    input logic clk, reset_n, admit,
    input hawkeye_mem_pkg::mem_request_t base_request, upload_request, download_request,
    output hawkeye_mem_pkg::mem_response_t base_response, upload_response, download_response,
    output hawkeye_mem_pkg::mem_request_t memory_request,
    input hawkeye_mem_pkg::mem_response_t memory_response,
    output logic idle, protocol_fault, base_read_empty
);
    localparam int READ_INDEX = READ_DEPTH > 1 ? $clog2(READ_DEPTH) : 1;
    localparam int WRITE_INDEX = WRITE_DEPTH > 1 ? $clog2(WRITE_DEPTH) : 1;
    localparam int READ_COUNT = $clog2(READ_DEPTH + 1);
    localparam int WRITE_COUNT = $clog2(WRITE_DEPTH + 1);

    // The incoming EMIF reset is already released in this clock domain.
    // Asynchronous assertion clears local permits immediately; only a
    // local clock edge enables request/response handshakes after release.
    (* preserve, dont_retime *) logic read_live, write_live;
    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            read_live <= 1'b0;
            write_live <= 1'b0;
        end else begin
            read_live <= 1'b1;
            write_live <= 1'b1;
        end
    end

    logic read_locked, read_grant, prefer_dma_read;
    logic write_locked, write_grant, prefer_dma_write;
    logic aw_sent, w_sent;
    logic [6:0] saved_awid;
    logic [READ_INDEX-1:0] read_head [2], read_tail [2];
    logic [WRITE_INDEX-1:0] write_head [2], write_tail [2];
    logic [READ_COUNT-1:0] read_count [2];
    logic [WRITE_COUNT-1:0] write_count [2];
    logic [6:0] read_ids [2][READ_DEPTH];
    (* ramstyle = "logic" *) logic [6:0] write_ids [2][WRITE_DEPTH];
    // Only AR writes the ring. Each return client advances a local head countdown.
    logic [7:0] read_lengths [2][READ_DEPTH];
    // Delay table updates one cycle, keeping grant, fault and reset
    // gating off the wide row decoders. The newest entry can already be
    // read before its commit, including full-queue replacement.
    wire [6:0] visible_write_id [2];
    logic [7:0] active_remaining [2];
    logic [1:0] read_expect_last;
    // A local copy of (read_count != 0) avoids a reduction on the path
    // from RID validation through response_fault to same-cycle AW/W.
    (* preserve, dont_retime *) logic [1:0] read_owned;
    wire [1:0] read_accept, read_room, write_room;
    wire base_read_in_ready, base_read_valid, base_read_last;
    wire [1:0] base_read_status;
    wire [6:0] base_read_id, direct_read_id;
    wire [255:0] base_read_data;
    wire base_write_in_ready, base_write_valid, base_write_empty;
    wire [1:0] base_write_status;
    wire [6:0] base_write_id;
    wire upload_write_in_ready, upload_write_valid, upload_write_empty;
    wire [1:0] upload_write_status;
    wire [6:0] upload_write_id;

    wire returned_write = memory_response.bid[0];
    wire base_read_known = memory_response.rid == 7'd0 && read_owned[0] &&
                           memory_response.rlast == read_expect_last[0];
    wire dma_read_known = memory_response.rid == 7'd1 && read_owned[1] &&
                          memory_response.rlast == read_expect_last[1];
    wire read_known = base_read_known || dma_read_known;
    wire write_known = memory_response.bid[6:1] == 0 && write_count[returned_write] != 0;
    wire route_base_r = read_live && memory_response.rvalid && base_read_known;
    // read_owned clears asynchronously and can only set on an AR accepted
    // after read_live. Keep the live gate on unowned response fault checks.
    wire route_dma_r = memory_response.rvalid && dma_read_known;
    wire route_b = write_live && memory_response.bvalid && write_known;
    assign read_accept = {route_dma_r && download_request.rready, route_base_r && base_read_in_ready};
    wire accept_b = route_b && (returned_write ? upload_write_in_ready : base_write_in_ready);
    wire response_fault = (read_live && memory_response.rvalid && !read_known) ||
                          (write_live && memory_response.bvalid && !write_known);
    wire accept_new = admit && !protocol_fault && !response_fault;

    wire base_read = base_request.arvalid && read_room[0];
    wire dma_read = download_request.arvalid && read_room[1];
    wire base_write = (base_request.awvalid || base_request.wvalid) && write_room[0];
    wire dma_write = (upload_request.awvalid || upload_request.wvalid) && write_room[1];
    wire read_owner = read_locked ? read_grant : dma_read && (!base_read || prefer_dma_read);
    wire write_owner = write_locked ? write_grant : dma_write && (!base_write || prefer_dma_write);
    wire [6:0] original_arid = read_owner ? download_request.arid : base_request.arid;
    wire [7:0] selected_arlen = read_owner ? download_request.arlen : base_request.arlen;
    wire [6:0] original_awid = write_owner ? upload_request.awid : base_request.awid;
    wire allow_read = read_live && (read_locked || (accept_new && (base_read || dma_read)));
    wire allow_write = write_live && (write_locked || (accept_new && (base_write || dma_write)));
    wire arvalid = allow_read && (read_owner ? download_request.arvalid : base_request.arvalid);
    wire awvalid = allow_write && (write_owner ? upload_request.awvalid : base_request.awvalid) && !aw_sent;
    wire wvalid = allow_write && (write_owner ? upload_request.wvalid : base_request.wvalid) && !w_sent;
    wire take_ar = arvalid && memory_response.arready;
    wire take_aw = awvalid && memory_response.awready;
    wire take_w = wvalid && memory_response.wready;
    wire take_write = write_live && (aw_sent || take_aw) && (w_sent || take_w);

    assign idle = read_live && write_live && accept_new && !allow_read && !allow_write &&
                  base_read_empty && base_write_empty && upload_write_empty && read_count[0] == 0 && read_count[1] == 0 && write_count[0] == 0 && write_count[1] == 0;

    // The Bank A owner decode and burst accounting finish at this boundary.
    // The codec and PIO see a stable full response, even while DDR advances.
    // read_live asynchronously clears the held-valid bit. Forward that bit
    // directly so the worker's read grant does not also decode read_live.
    hawkeye_pr_read_buffer #(
        .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1), .REGISTER_OUTPUT(REGISTER_BASE_READ_OUTPUT),
        .USE_HELD_VALID(REGISTER_BASE_READ_OUTPUT)
    ) base_read_return (
        .clk, .reset_n(read_live),
        .input_valid(route_base_r), .input_ready(base_read_in_ready),
        .input_payload({memory_response.rlast, memory_response.rresp,
                        read_ids[0][read_head[0]], memory_response.rdata}),
        .output_valid(base_read_valid), .output_ready(read_live && base_request.rready),
        .output_payload({base_read_last, base_read_status, base_read_id, base_read_data}),
        .empty(base_read_empty)
    );

    // Retire the write-ID credit when its response is saved. The codec
    // bridge sees only the registered response and may stall independently.
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1)) base_write_return (
        .clk, .reset_n,
        .input_valid(route_b && !returned_write), .input_ready(base_write_in_ready),
        .input_payload({memory_response.bresp, visible_write_id[0]}),
        .output_valid(base_write_valid), .output_ready(write_live && base_request.bready),
        .output_payload({base_write_status, base_write_id}), .empty(base_write_empty)
    );

    // A DDR B response retires its downstream credit once saved in this
    // queue. H2C observes the retained ID/status only on the later B handshake.
    hawkeye_pr_read_buffer #(.WIDTH(9), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1), .INDEPENDENT_OCCUPANCY_FLAGS(1'b1)) upload_write_return (
        .clk, .reset_n,
        .input_valid(route_b && returned_write), .input_ready(upload_write_in_ready),
        .input_payload({memory_response.bresp, visible_write_id[1]}),
        .output_valid(upload_write_valid), .output_ready(write_live && upload_request.bready),
        .output_payload({upload_write_status, upload_write_id}), .empty(upload_write_empty)
    );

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
        memory_request.rready = |read_accept;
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
        base_response.rvalid = base_read_valid;
        base_response.rlast = base_read_last;
        base_response.rresp = base_read_status;
        base_response.rid = base_read_id;
        base_response.rdata = base_read_data;
        if (route_dma_r) begin
            download_response.rvalid = 1;
            download_response.rlast = memory_response.rlast;
            download_response.rresp = memory_response.rresp;
            download_response.rid = direct_read_id;
            download_response.rdata = memory_response.rdata;
        end
        base_response.bvalid = write_live && base_write_valid;
        base_response.bresp = base_write_status;
        base_response.bid = base_write_id;
        upload_response.bvalid = write_live && upload_write_valid;
        upload_response.bresp = upload_write_status;
        upload_response.bid = upload_write_id;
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
        wire dequeue_read = read_accept[client] && memory_response.rlast;
        wire enqueue_write = take_write && write_owner == 1'(client);
        wire dequeue_write = accept_b && returned_write == 1'(client);
        wire advance_beat = read_accept[client] && !memory_response.rlast;
        wire [READ_INDEX-1:0] next_read_head = read_head[client] == READ_INDEX'(READ_DEPTH-1)
                                           ? '0 : read_head[client] + 1'b1;

        assign read_room[client] = read_count[client] != READ_COUNT'(READ_DEPTH) || dequeue_read;
        // Host mux grants see a freed slot on the following clock.
        // Locked grants, acceptance, ID checks and retirement are unchanged.
        // Reclaim can affect room only at full occupancy. In that case
        // this client necessarily owns a response. Decode its BID and local
        // FIFO space directly, avoiding the indexed count and ready mux on
        // the 288-bit write data selection. The actual dequeue, protocol
        // fault and BREADY still require the original ownership checks.
        wire reclaim_write = write_live && memory_response.bvalid &&
                             memory_response.bid == 7'(client) &&
                             (client == 0 ? base_write_in_ready : upload_write_in_ready);
        assign write_room[client] = write_count[client] != WRITE_COUNT'(WRITE_DEPTH) ||
                                    (!REGISTERED_WRITE_ROOM && reclaim_write);

        if (client == 1) begin : direct_return
            if (CACHE_DIRECT_READ_ID) begin : cached_id
                (* preserve, dont_retime *) logic [6:0] head_id;
                // Advance the restored ID with the read ledger. Empty and
                // last-token replacement bypass the not-yet-written ring.
                // Route qualification suppresses the unowned value at reset.
                always_ff @(posedge clk) begin
                    if (enqueue_read && (read_count[client] == 0 || (dequeue_read && read_count[client] == 1)))
                        head_id <= original_arid;
                    else if (dequeue_read && read_count[client] != 1)
                        head_id <= read_ids[client][next_read_head];
                end
                assign direct_read_id = head_id;
            end else begin : table_id
                assign direct_read_id = read_ids[client][read_head[client]];
            end
        end

        // The tables and their delayed writes carry data only. All
        // ownership still comes from the original resettable ledgers.
        logic length_pending, id_pending;
        logic [READ_INDEX-1:0] length_slot;
        logic [WRITE_INDEX-1:0] id_slot;
        logic [7:0] pending_length;
        logic [6:0] pending_id;
        wire [7:0] next_length = length_pending && length_slot == next_read_head ?
            pending_length : read_lengths[client][next_read_head];
        assign visible_write_id[client] = id_pending && id_slot == write_head[client] ?
            pending_id : write_ids[client][write_head[client]];
        always_ff @(posedge clk) begin
            if (enqueue_read) read_ids[client][read_tail[client]] <= original_arid;
            length_pending <= enqueue_read;
            length_slot <= read_tail[client];
            pending_length <= client==0 ? base_request.arlen : download_request.arlen;
            if (length_pending) read_lengths[client][length_slot] <= pending_length;
            id_pending <= enqueue_write;
            id_slot <= write_tail[client];
            pending_id <= aw_sent ? saved_awid : (client==0 ? base_request.awid : upload_request.awid);
            if (id_pending) write_ids[client][id_slot] <= pending_id;
        end

        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) begin
                read_head[client] <= 0;
                read_tail[client] <= 0;
                read_count[client] <= 0;
                read_owned[client] <= 0;
                read_expect_last[client] <= 0;
                active_remaining[client] <= 0;
                write_head[client] <= 0;
                write_tail[client] <= 0;
                write_count[client] <= 0;
            end else begin
                if (enqueue_read)
                    read_tail[client] <= read_tail[client] == READ_INDEX'(READ_DEPTH-1) ? '0 : read_tail[client] + 1'b1;
                if (dequeue_read)
                    read_head[client] <= next_read_head;
                // Keep the current token decoded before the incoming RID arrives.
                // An empty queue or a last-token replacement gets its value from AR.
                if (enqueue_read && (read_count[client] == 0 || (dequeue_read && read_count[client] == 1))) begin
                    active_remaining[client] <= selected_arlen;
                    read_expect_last[client] <= selected_arlen == 0;
                end else if (dequeue_read && read_count[client] != 1) begin
                    active_remaining[client] <= next_length;
                    read_expect_last[client] <= next_length == 0;
                end else if (advance_beat) begin
                    active_remaining[client] <= active_remaining[client] - 1'b1;
                    read_expect_last[client] <= active_remaining[client] == 1;
                end
                if (enqueue_write)
                    write_tail[client] <= write_tail[client] == WRITE_INDEX'(WRITE_DEPTH-1) ? '0 : write_tail[client] + 1'b1;
                if (dequeue_write)
                    write_head[client] <= write_head[client] == WRITE_INDEX'(WRITE_DEPTH-1) ? '0 : write_head[client] + 1'b1;
                // A simultaneous final beat and AR always leaves a token,
                // including replacement of the only outstanding burst.
                if (enqueue_read)
                    read_owned[client] <= 1;
                else if (dequeue_read)
                    read_owned[client] <= read_count[client] != 1;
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
