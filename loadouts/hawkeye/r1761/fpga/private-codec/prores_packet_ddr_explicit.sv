// Live compressed ProRes input from a bounded DDR slot. A new frame's ingress
// owns AW/W/B until every packet-store response retires. During decode the
// packet reader owns AR/R and the provisional NV12 writer owns AW/W/B.
// rst is common to the AXI port and its client. cancel_load drains accepted
// ingress writes without publishing and applies before decode starts.
module prores_packet_ddr_explicit #(
    parameter logic [32:0] PACKET_BASE = 33'h102000000,
    parameter logic [32:0] SURFACE0 = 33'h100000000, SURFACE1 = 33'h101000000,
    parameter bit EXPLICIT_SLOT = 0,
    parameter logic [32:0] SURFACE2 = 33'h104400000,
    parameter bit USE_WORKER_RESET_REPLICAS = 1'b0,
    parameter int WORKERS = 4,
    localparam int OWNER_BITS = $clog2(WORKERS)
) (
    input  logic clk, rst, quiesce, cancel_load,
    input  logic [WORKERS-1:0] codec_worker_rst,
    output logic quiesced,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [23:0] cmd_bytes,
    // Preloaded commands come from a wrapper that held the scratch lease and
    // already observed trusted ingress completion and release of the port.
    input  logic cmd_slot, cmd_preloaded, dual_packet,
    input  logic [1:0] cmd_physical_slot,
    input  logic [32:0] cmd_packet_donor_base, cmd_surface_donor_base,
    input  logic load_valid,
    output logic load_ready,
    input  logic [255:0] load_data,
    input  logic [31:0] load_strb,
    input  logic load_last,
    output logic decode_started,
    output logic done_valid, surface_valid,
    input  logic done_ready,
    output logic [7:0] done_status,
    output logic [32:0] published_base,
    output logic awvalid, wvalid, bready,
    input  logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic [1:0] bresp,
    input  logic [6:0] bid,
    output logic arvalid, rready,
    input  logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata
);
    localparam logic [23:0] MAX_PACKET = 24'h800000;
    localparam logic [7:0] BAD_LENGTH=8'hf4, BAD_LOAD=8'hf5, BAD_RESPONSE=8'hf6, CANCELED=8'hf7;
    localparam logic [7:0] BAD_SLOT = 8'hf8;
    typedef enum logic [2:0] {IDLE, LOAD, DRAIN, START, RUN, REPORT} state_t;
    state_t state;
    logic [23:0] size, loaded, remaining;
    logic [5:0] load_count;
    logic [31:0] expected_strb, saved_strb;
    logic [255:0] saved_data;
    logic [32:0] saved_addr, surface;
    logic [7:0] fault;
    logic [3:0] pending_b;
    logic sending, aw_sent, w_sent, pair_sent, receive_b, bad_b;
    logic load_accept, malformed, final_beat, start_ready, writer_ready, reader_idle;
    logic out_valid, out_ready, decode_done, decode_done_ready;
    logic [23:0] out_offset;
    logic [3:0] out_count;
    logic [31:0] out_data;
    logic [2:0] out_row;
    logic [4:0] decode_status;
    logic request_valid, request_ready, response_valid, response_ready, response_error;
    logic [OWNER_BITS-1:0] request_lane, response_lane;
    logic [23:0] request_offset;
    logic [3:0] request_bytes;
    logic [7:0] request_span;
    logic [63:0] response_data;
    logic writer_done, writer_surface, writer_awvalid, writer_wvalid, writer_bready;
    logic line_valid,line_ready,line_done,line_fault,line_abort; logic [16:0] line_addr; logic [255:0] line_data;
    logic [7:0] writer_status;
    logic [32:0] writer_awaddr, writer_base;
    logic [255:0] writer_wdata;
    logic [31:0] writer_wstrb;

    assign cmd_ready = !rst && !quiesce && state == IDLE;
    assign quiesced = !rst && state == IDLE;
    assign remaining = size - loaded;
    assign final_beat = remaining <= 24'd32;
    assign load_count = final_beat ? 6'(remaining) : 6'd32;
    assign expected_strb = 32'hffffffff >> (6'd32 - load_count);
    assign load_ready = !rst && !cancel_load && state == LOAD && !sending && pending_b < 8 && !bad_b;
    assign load_accept = load_valid && load_ready;
    assign malformed = load_accept && (load_last != final_beat || load_strb != expected_strb);
    assign pair_sent = sending && (aw_sent || awready) && (w_sent || wready);
    assign receive_b = !rst && state != RUN && bvalid && pending_b != 0;
    assign bad_b = receive_b && (bresp != 0 || bid != 0);
    assign decode_started = !rst && !cancel_load && state == START && start_ready && writer_ready;

    logic [32:0] reader_addr;
    logic [32:0] packet_offset;
    logic [32:0] selected_packet_offset, selected_surface;
    logic [33:0] selected_packet_base, packet_end, surface_end;
    logic explicit_descriptor_ok;
    localparam logic [33:0] DONOR_END = 34'h200000000;

    // All packet offsets are multiples of 4 KiB. The untouched cache may
    // calculate page offsets relative to PACKET_BASE plus its local line.
    always_comb begin
        case (cmd_physical_slot)
            0: begin selected_packet_offset = 0; selected_surface = SURFACE0; end
            1: begin selected_packet_offset = 33'h00400000; selected_surface = SURFACE1; end
            default: begin selected_packet_offset = 33'h02000000; selected_surface = SURFACE2; end
        endcase
        selected_packet_base = {1'b0, PACKET_BASE} + {1'b0, selected_packet_offset};
        packet_end = selected_packet_base + 34'h003fff80;
        surface_end = {1'b0, selected_surface} + 34'h00400000;
        explicit_descriptor_ok = cmd_physical_slot < 3 && cmd_preloaded &&
                                 !selected_packet_base[33] && packet_end <= DONOR_END &&
                                 surface_end <= DONOR_END && selected_surface[4:0] == 0 &&
                                 ({1'b0, selected_surface} >= packet_end || selected_packet_base >= surface_end) &&
                                 cmd_packet_donor_base == selected_packet_base[32:0] &&
                                 cmd_surface_donor_base == selected_surface;
    end
    assign araddr = reader_addr + packet_offset;
    assign awvalid = !rst && (state == RUN ? writer_awvalid : sending && !aw_sent);
    assign awaddr = state == RUN ? writer_awaddr : saved_addr;
    assign wvalid = !rst && (state == RUN ? writer_wvalid : sending && !w_sent);
    assign wdata = state == RUN ? writer_wdata : saved_data;
    assign wstrb = state == RUN ? writer_wstrb : saved_strb;
    assign bready = !rst && (state == RUN ? writer_bready : pending_b != 0);
    assign done_valid = !rst && (state == REPORT || (state == RUN && writer_done && reader_idle));
    assign surface_valid = done_valid && state == RUN && writer_surface;
    assign done_status = state == RUN ? writer_status : fault;
    assign published_base = state == RUN ? writer_base : surface;

    // The size is private while idle. Sample it on the accepted command's
    // original edge, with no lane admission or range check in its enable.
    // All consumers use it only after that edge and while this packet owns it.
    always_ff @(posedge clk)
        if (state == IDLE) size <= cmd_bytes;

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            pending_b <= 0;
            sending <= 0;
            fault <= 0;
        end else begin
            case (state)
                IDLE: if (cmd_valid && cmd_ready) begin
                    loaded <= 0;
                    packet_offset <= EXPLICIT_SLOT ? selected_packet_offset :
                                     (dual_packet && cmd_slot ? 33'h400000 : 33'd0);
                    surface <= EXPLICIT_SLOT ? selected_surface : (cmd_slot ? SURFACE1 : SURFACE0);
                    fault <= 0;
                    if (EXPLICIT_SLOT && !explicit_descriptor_ok) begin
                        fault <= BAD_SLOT;
                        state <= REPORT;
                    end else if (cmd_bytes < 36 ||
                                 cmd_bytes > ((EXPLICIT_SLOT || dual_packet) ? 24'h3fff80 : MAX_PACKET)) begin
                        fault <= BAD_LENGTH;
                        state <= REPORT;
                    end else state <= cmd_preloaded ? START : LOAD;
                end
                LOAD: begin
                    if (bad_b || cancel_load || malformed || (load_accept && final_beat)) state <= DRAIN;
                    if (load_accept && !malformed) begin
                        saved_addr <= PACKET_BASE + packet_offset + {9'd0,loaded};
                        saved_data <= load_data;
                        saved_strb <= load_strb;
                        loaded <= loaded + {18'd0,load_count};
                        aw_sent <= 0;
                        w_sent <= 0;
                        sending <= 1;
                    end
                end
                DRAIN: if (!sending && pending_b == 0)
                    state <= (fault != 0 || cancel_load) ? REPORT : START;
                START: if (cancel_load) begin
                    state <= REPORT;
                    fault <= CANCELED;
                end else if (decode_started) state <= RUN;
                RUN: if (done_valid && done_ready) state <= IDLE;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
            if ((state == LOAD || state == DRAIN) && fault == 0) begin
                if (bad_b) fault <= BAD_RESPONSE;
                else if (cancel_load) fault <= CANCELED;
                else if (malformed) fault <= BAD_LOAD;
            end
            if (sending) begin
                if (awready) aw_sent <= 1;
                if (wready) w_sent <= 1;
                if (pair_sent) sending <= 0;
            end
            case ({pair_sent,receive_b})
                2'b10: pending_b <= pending_b + 1'b1;
                2'b01: pending_b <= pending_b - 1'b1;
                default: ;
            endcase
        end
    end

    // Circular rotation for four or six requesters. Keep the carry bit
    // until after wrapping so 5 + 5 selects worker 4, never 2 or 7.
    function automatic logic [OWNER_BITS-1:0] rotate_owner(
        input logic [OWNER_BITS-1:0] first, input int delta);
        logic [OWNER_BITS:0] sum;
        sum = {1'b0,first} + (OWNER_BITS+1)'(delta);
        return OWNER_BITS'(sum >= (OWNER_BITS+1)'(WORKERS) ? sum - (OWNER_BITS+1)'(WORKERS) : sum);
    endfunction

    // Prefer the first offered lane at or above first, wrapping only when
    // that whole range is empty. Both priority scans use static bit indices.
    function automatic logic [OWNER_BITS-1:0] pick_owner(
        input logic [OWNER_BITS-1:0] first, input logic [WORKERS-1:0] offers);
        logic [WORKERS-1:0] forward;
        logic [OWNER_BITS-1:0] direct_pick, wrap_pick;
        forward = offers & ({WORKERS{1'b1}} << first);
        direct_pick = '0;
        wrap_pick = first;
        for (int k=WORKERS-1; k>=0; k--) begin
            if (forward[k]) direct_pick = OWNER_BITS'(k);
            if (offers[k]) wrap_pick = OWNER_BITS'(k);
        end
        return (|forward) ? direct_pick : wrap_pick;
    endfunction

    logic [WORKERS-1:0] cache_idle, cache_req_ready, cache_rsp_valid, cache_rsp_error;
    logic [WORKERS-1:0] cache_arvalid, cache_rready;
    logic [32:0] cache_araddr [WORKERS];
    logic [7:0] cache_arlen [WORKERS];
    logic [63:0] cache_rsp_data [WORKERS];

    // Up to one byte request per cache and three in-order AXI read bursts may
    // be in flight. Each cache retains its request through lookup/refill.
    // All decoder reads use AXI ID zero; a four-entry FIFO tracks each accepted
    // burst owner until its last accepted R beat. AXI guarantees same-ID order.
    logic [OWNER_BITS-1:0] ar_pick, ar_held_pick, ar_prefer, rsp_pick, rsp_held_pick, rsp_prefer;
    logic ar_held, rsp_held;
    logic [OWNER_BITS-1:0] ar_owner_fifo [4];
    logic [1:0] ar_rd, ar_wr;
    logic [2:0] ar_owners;
    logic ar_take, ar_retire, rsp_take;
    logic [OWNER_BITS-1:0] ar_owner;
    logic [OWNER_BITS-1:0] ar_candidate, rsp_candidate;
    assign ar_candidate = pick_owner(ar_prefer, cache_arvalid);
    assign rsp_candidate = pick_owner(rsp_prefer, cache_rsp_valid);
    assign ar_pick = ar_held ? ar_held_pick : ar_candidate;
    assign rsp_pick = rsp_held ? rsp_held_pick : rsp_candidate;
    assign ar_owner = ar_owner_fifo[ar_rd];
    assign reader_idle = &cache_idle && ar_owners == 0 && !ar_held && !rsp_held;
    assign request_ready = cache_req_ready[request_lane];
    assign response_lane = rsp_pick;
    assign response_valid = !rst && (rsp_held || |cache_rsp_valid);
    assign response_error = cache_rsp_error[rsp_pick];
    assign response_data = cache_rsp_data[rsp_pick];
    assign rsp_take = response_valid && response_ready;
    assign arvalid = !rst && ar_owners < 3 && (ar_held || |cache_arvalid);
    assign reader_addr = cache_araddr[ar_pick];
    assign arlen = cache_arlen[ar_pick];
    assign ar_take = arvalid && arready;
    assign rready = !rst && ar_owners != 0 && cache_rready[ar_owner];
    assign ar_retire = rvalid && rready && rlast;
    always_ff @(posedge clk) begin
        if (rst) begin
            ar_rd <= 0; ar_wr <= 0; ar_owners <= 0;
            ar_held <= 0; rsp_held <= 0;
            ar_prefer <= 0; rsp_prefer <= 0;
        end else begin
            if (ar_take) begin
                ar_owner_fifo[ar_wr] <= ar_pick;
                ar_wr <= ar_wr + 1'b1;
                ar_prefer <= rotate_owner(ar_pick, 1);
                ar_held <= 0;
            end else if (arvalid && !ar_held) begin
                ar_held <= 1;
                ar_held_pick <= ar_pick;
            end
            if (ar_retire) ar_rd <= ar_rd + 1'b1;
            case ({ar_take, ar_retire})
                2'b10: ar_owners <= ar_owners + 1'b1;
                2'b01: ar_owners <= ar_owners - 1'b1;
                default: ;
            endcase
            if (rsp_take) begin
                rsp_prefer <= rotate_owner(rsp_pick, 1);
                rsp_held <= 0;
            end else if (response_valid && !rsp_held) begin
                rsp_held <= 1;
                rsp_held_pick <= rsp_pick;
            end
        end
    end
    `ifndef SYNTHESIS
    // The three accepted bursts may have any of six distinct owners. The
    // queue still has four storage entries and wraps independently of worker ID.
    always_ff @(posedge clk) if (!rst) begin
        assert (ar_owners <= 3);
        if (arvalid) assert (int'(ar_pick) < WORKERS && cache_arvalid[ar_pick]);
        if (response_valid) assert (int'(rsp_pick) < WORKERS && cache_rsp_valid[rsp_pick]);
        if (ar_owners != 0) assert (int'(ar_owner) < WORKERS);
        if (request_valid) assert (int'(request_lane) < WORKERS);
        if (ar_held) assert (arvalid && ar_pick == ar_held_pick);
        if (rsp_held) assert (response_valid && rsp_pick == rsp_held_pick);
    end
    `endif
    for (genvar lane = 0; lane < WORKERS; lane++) begin : caches
        p4v2_prores_packet_axi_read #(.PACKET_BASE(PACKET_BASE)) reader (
            .clk,.rst,.begin_packet(decode_started),.active(state == RUN),.packet_bytes(size),.idle(cache_idle[lane]),
            .req_valid(request_valid && request_lane == OWNER_BITS'(lane)),.req_ready(cache_req_ready[lane]),
            .req_offset(request_offset),.req_bytes(request_bytes),.req_span(request_span),.rsp_valid(cache_rsp_valid[lane]),
            .rsp_ready(response_ready && response_valid && rsp_pick == OWNER_BITS'(lane)),.rsp_data(cache_rsp_data[lane]),.rsp_error(cache_rsp_error[lane]),
            .arvalid(cache_arvalid[lane]),.arready(arvalid && arready && ar_pick == OWNER_BITS'(lane)),.araddr(cache_araddr[lane]),
            .arlen(cache_arlen[lane]),.rvalid(rvalid && ar_owners != 0 && ar_owner == OWNER_BITS'(lane)),.rlast,.rready(cache_rready[lane]),.rresp,.rid,.rdata
        );
    end
    p4v2_prores_frame_half_nv12 #(.WORKERS(WORKERS)) decoder (
        .clk,.rst,.codec_worker_rst(USE_WORKER_RESET_REPLICAS ? codec_worker_rst : {WORKERS{rst}}),
        .start_valid(!cancel_load && state == START && writer_ready),.start_ready,.frame_bytes(size),
        .mem_req_valid(request_valid),.mem_req_ready(request_ready),.mem_req_offset(request_offset),
        .mem_req_bytes(request_bytes),.mem_req_span(request_span),.mem_req_worker(request_lane),.mem_rsp_valid(response_valid),.mem_rsp_worker(response_lane),.mem_rsp_ready(response_ready),
        .mem_rsp_data(response_data),.mem_rsp_error(response_error),
        .write_valid(out_valid),.write_ready(out_ready),.write_offset(out_offset),.write_count(out_count),.write_data(out_data),.write_row(out_row),
        .line_valid,.line_ready,.line_addr,.line_data,.line_done,.line_fault,.line_abort,
        .done_valid(decode_done),.done_ready(decode_done_ready),.done_status(decode_status)
    );
    p4v2_live_writer writer (
        .clk,.rst,.start_valid(!cancel_load && state == START && start_ready),.start_ready(writer_ready),
        .surface_base(surface),.line_valid,.line_ready,.line_addr,.line_data,.line_done,.line_fault,.line_abort,.decode_done_valid(decode_done),.decode_done_ready,
        .decode_status,.done_valid(writer_done),.surface_valid(writer_surface),.done_ready(done_ready && reader_idle),
        .done_status(writer_status),.published_base(writer_base),.awvalid(writer_awvalid),
        .awready(awready && state == RUN),.awaddr(writer_awaddr),.wvalid(writer_wvalid),.wready(wready && state == RUN),
        .wdata(writer_wdata),.wstrb(writer_wstrb),.bvalid(bvalid && state == RUN),.bready(writer_bready),.bresp,.bid
    );
endmodule
