// Live compressed ProRes input from a bounded DDR slot. A new frame's ingress
// owns AW/W/B until every packet-store response retires. During decode the
// packet reader owns AR/R and the provisional NV12 writer owns AW/W/B.
// rst is common to the AXI port and its client. cancel_load drains accepted
// ingress writes without publishing and applies before decode starts.
module prores_packet_ddr #(
    parameter logic [32:0] PACKET_BASE = 33'h102000000,
    parameter logic [32:0] SURFACE0 = 33'h100000000, SURFACE1 = 33'h101000000
) (
    input  logic clk, rst, quiesce, cancel_load,
    output logic quiesced,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [23:0] cmd_bytes,
    // Preloaded commands come from a wrapper that held the scratch lease and
    // already observed trusted ingress completion and release of the port.
    input  logic cmd_slot, cmd_preloaded, dual_packet,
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
    logic [1:0] request_lane, reader_owner;
    logic [23:0] request_offset;
    logic [3:0] request_bytes;
    logic [63:0] response_data;
    logic writer_done, writer_surface, writer_awvalid, writer_wvalid, writer_bready;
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
                    size <= cmd_bytes;
                    packet_offset <= dual_packet && cmd_slot ? 33'h400000 : 33'd0;
                    surface <= cmd_slot ? SURFACE1 : SURFACE0;
                    fault <= 0;
                    if (cmd_bytes < 36 || cmd_bytes > (dual_packet ? 24'h3fff80 : MAX_PACKET)) begin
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

    logic [3:0] cache_idle, cache_req_ready, cache_rsp_valid, cache_rsp_error;
    logic [3:0] cache_arvalid, cache_rready;
    logic [32:0] cache_araddr [4];
    logic [7:0] cache_arlen [4];
    logic [63:0] cache_rsp_data [4];

    // The frame scheduler permits only one outstanding byte request. Retain
    // its origin through all beats and the response. Separate tags keep one
    // worker's slice refill from evicting the other worker's current slice.
    always_ff @(posedge clk) begin
        if (rst) reader_owner <= 0;
        else if (request_valid && request_ready) reader_owner <= request_lane;
    end
    assign reader_idle = &cache_idle;
    assign request_ready = cache_req_ready[request_lane];
    assign response_valid = cache_rsp_valid[reader_owner];
    assign response_error = cache_rsp_error[reader_owner];
    assign response_data = cache_rsp_data[reader_owner];
    assign arvalid = cache_arvalid[reader_owner];
    assign reader_addr = cache_araddr[reader_owner];
    assign arlen = cache_arlen[reader_owner];
    assign rready = cache_rready[reader_owner];

    for (genvar lane = 0; lane < 4; lane++) begin : caches
        prores_packet_axi_read #(.PACKET_BASE(PACKET_BASE)) reader (
            .clk,.rst,.begin_packet(decode_started),.active(state == RUN),.packet_bytes(size),.idle(cache_idle[lane]),
            .req_valid(request_valid && request_lane == 2'(lane)),.req_ready(cache_req_ready[lane]),
            .req_offset(request_offset),.req_bytes(request_bytes),.rsp_valid(cache_rsp_valid[lane]),
            .rsp_ready(response_ready && reader_owner == 2'(lane)),.rsp_data(cache_rsp_data[lane]),.rsp_error(cache_rsp_error[lane]),
            .arvalid(cache_arvalid[lane]),.arready(arready && reader_owner == 2'(lane)),.araddr(cache_araddr[lane]),
            .arlen(cache_arlen[lane]),.rvalid(rvalid && reader_owner == 2'(lane)),.rlast,.rready(cache_rready[lane]),.rresp,.rid,.rdata
        );
    end
    prores_frame_half_nv12 decoder (
        .clk,.rst,.start_valid(!cancel_load && state == START && writer_ready),.start_ready,.frame_bytes(size),
        .mem_req_valid(request_valid),.mem_req_ready(request_ready),.mem_req_offset(request_offset),
        .mem_req_bytes(request_bytes),.mem_req_worker(request_lane),.mem_rsp_valid(response_valid),.mem_rsp_ready(response_ready),
        .mem_rsp_data(response_data),.mem_rsp_error(response_error),
        .write_valid(out_valid),.write_ready(out_ready),.write_offset(out_offset),.write_count(out_count),.write_data(out_data),.write_row(out_row),
        .done_valid(decode_done),.done_ready(decode_done_ready),.done_status(decode_status)
    );
    prores_half_nv12_bank2b writer (
        .clk,.rst,.quiesce(1'b0),.quiesced(),.start_valid(!cancel_load && state == START && start_ready),.start_ready(writer_ready),
        .surface_base(surface),.write_valid(out_valid),.write_ready(out_ready),.write_offset(out_offset),
        .write_count(out_count),.write_data(out_data),.write_row(out_row),.decode_done_valid(decode_done),.decode_done_ready,
        .decode_status,.done_valid(writer_done),.surface_valid(writer_surface),.done_ready(done_ready && reader_idle),
        .done_status(writer_status),.published_base(writer_base),.awvalid(writer_awvalid),
        .awready(awready && state == RUN),.awaddr(writer_awaddr),.wvalid(writer_wvalid),.wready(wready && state == RUN),
        .wdata(writer_wdata),.wstrb(writer_wstrb),.bvalid(bvalid && state == RUN),.bready(writer_bready),.bresp,.bid
    );
endmodule
