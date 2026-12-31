// Join independently decoded slice sequences at the existing column
// boundary. Each worker parses the same packet but decodes only its slices.
module p4v2_prores_frame_decode #(
    parameter bit OVERLAP = 1'b0,
    parameter bit PARALLEL_SLICES = OVERLAP,
    parameter int WORKERS = 4,
    localparam int OWNER_BITS = $clog2(WORKERS)
) (
    input logic clk, rst,
    input logic [WORKERS-1:0] codec_worker_rst,
    input logic start_valid,
    output logic start_ready,
    input logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [7:0] mem_req_span,
    output logic [OWNER_BITS-1:0] mem_req_worker,
    input logic mem_rsp_valid,
    input logic [OWNER_BITS-1:0] mem_rsp_worker,
    output logic mem_rsp_ready,
    input logic [63:0] mem_rsp_data,
    input logic mem_rsp_error,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [11:0] pixel_x, pixel_y,
    output logic [79:0] pixels,
    output logic write_valid,
    input logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [31:0] write_data,
    output logic [2:0] write_row,
    output logic line_valid, input logic line_ready, output logic [16:0] line_addr,
    output logic [255:0] line_data, output logic line_done, line_fault, input logic line_abort,
    output logic done_valid,
    input logic done_ready,
    output logic [4:0] done_status
);
    // Circular rotation for five requesters. Keep the carry bit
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

    initial if (WORKERS != 5) $error("Trial 85 expects five slice workers");

    if (!PARALLEL_SLICES) begin : serial
        assign mem_req_worker = 0;
        p4v2_prores_frame_decode_worker #(.WORKERS(WORKERS),.OVERLAP(OVERLAP)) worker (.pixel_slice(), .pixel_slice_last(), .*);
    end else begin : parallel
        typedef enum logic [1:0] {IDLE, RUN, DRAIN, COMPLETE} state_t;
        state_t state;

        logic [WORKERS-1:0] worker_start_ready, worker_req, worker_req_ready, worker_rsp_ready;
        logic [WORKERS-1:0] worker_pixel_valid, worker_pixel_ready, worker_slice_last, worker_done;
        logic [1:0] worker_plane [WORKERS];
        logic [3:0] worker_req_bytes [WORKERS];
        logic [7:0] worker_req_span [WORKERS], held_span;
        logic [4:0] worker_status [WORKERS];
        logic [11:0] worker_x [WORKERS], worker_y [WORKERS];
        logic [15:0] worker_slice [WORKERS];
        logic [23:0] worker_req_offset [WORKERS];
        logic [79:0] worker_pixels [WORKERS];

        logic fault, out_of_order;
        logic [4:0] failed_status;
        logic [OWNER_BITS-1:0] select_req, request_pick, prefer_worker, held_pick;
        logic request_held, pixel_advance, output_valid;
        logic [WORKERS-1:0] pending_mask;
        logic [23:0] held_offset;
        logic [3:0] held_bytes;
        logic [WORKERS-1:0] norm_valid, norm_ready, scale_valid, scale_ready, scale_half, scale_fault;
        logic [1:0] norm_plane [WORKERS];
        logic [11:0] norm_x [WORKERS], norm_y [WORKERS];
        logic [3:0] norm_count [WORKERS], scale_count [WORKERS];
        logic [63:0] norm_data [WORKERS];
        logic [23:0] scale_offset [WORKERS];
        logic [31:0] scale_data [WORKERS];
        logic [2:0] scale_row [WORKERS];
        logic [15:0] norm_slice [WORKERS], scale_slice [WORKERS];
        logic [WORKERS-1:0] norm_last, scale_last;
        typedef struct packed {
            logic [23:0] offset;
            logic [3:0] count;
            logic [31:0] data;
            logic [2:0] row;
            logic [15:0] slice;
            logic last;
        } scaled_token_t;
        logic [8:0] fifo_used [WORKERS];
        logic [WORKERS-1:0] fifo_push, fifo_pop, fifo_nonempty, fifo_input_ready;
        scaled_token_t fifo_head [WORKERS];
        logic [WORKERS-1:0] reservation_valid, reservation_ready;
        logic reservation_pending;
        logic [23:0] reservation_offset [WORKERS];
        logic [3:0] reservation_count [WORKERS];
        logic [31:0] reservation_data [WORKERS];
        logic [2:0] reservation_row [WORKERS];
        for (genvar q=0; q<WORKERS; q++) begin : slice_fifo
            logic consume;
            assign reservation_valid[q] = state == RUN && !fault && !line_abort && fifo_nonempty[q];
            assign reservation_offset[q] = fifo_head[q].offset;
            assign reservation_count[q] = fifo_head[q].count;
            assign reservation_data[q] = fifo_head[q].data;
            assign reservation_row[q] = fifo_head[q].row;
            assign consume = state == RUN && !fault && (line_abort || reservation_ready[q]);
            assign fifo_pop[q] = fifo_nonempty[q] && consume;
            assign fifo_push[q] = scale_valid[q] && scale_ready[q];
            p4v2_scaled_sync_fifo #(.WIDTH($bits(scaled_token_t)),.DEPTH(256),.CAPTURE_BYPASS_EARLY(1'b1)) token_fifo (
                .clk,.rst,.flush(state == DRAIN || (state == IDLE && start_valid && start_ready)),
                .in_valid(scale_valid[q] && state == RUN),.in_ready(fifo_input_ready[q]),
                .in_data({scale_offset[q],scale_count[q],scale_data[q],scale_row[q],scale_slice[q],scale_last[q]}),
                .out_valid(fifo_nonempty[q]),.out_ready(consume),.out_data(fifo_head[q]),.used(fifo_used[q])
            );
        end
        p4v2_four_bank_window #(.WORKERS(WORKERS)) reservation (
            .clk,.rst(rst||line_done),.start(start_valid&&start_ready),
            .finish(done_valid&&done_ready&&done_status==0),.cancel(line_abort||(done_valid&&done_ready&&done_status!=0)),
            .expected_bytes(32'd3110400),.expected_lines(32'd97200),
            .in_valid(reservation_valid),.in_ready(reservation_ready),.in_offset(reservation_offset),.in_count(reservation_count),
            .in_data(reservation_data),.in_row(reservation_row),.out_valid(line_valid),.out_ready(line_ready),
            .out_line(line_addr),.out_bank(),.out_group(),.pending(reservation_pending),.out_data(line_data),.fault(line_fault),.done(line_done));


        assign start_ready = !rst && state == IDLE && (&worker_start_ready);
        assign done_valid = !rst && state == COMPLETE;
        assign request_pick = request_held ? held_pick : select_req;
        assign mem_req_worker = request_pick;
        // Each worker owns exactly one cache and a pending bit. Cache
        // hits can retire while up to three DDR misses remain outstanding.
        // Accept stalled offers through DRAIN before completing the fault.
        assign mem_req_valid = !rst && (request_held || (state == RUN && |(worker_req & ~pending_mask)));
        assign mem_req_offset = request_held ? held_offset : worker_req_offset[request_pick];
        assign mem_req_span = request_held ? held_span : worker_req_span[request_pick];
        assign mem_req_bytes = request_held ? held_bytes : worker_req_bytes[request_pick];
        assign mem_rsp_ready = !rst && pending_mask[mem_rsp_worker] && (state == DRAIN || worker_rsp_ready[mem_rsp_worker]);

        assign pixel_valid = 1'b0;
        assign write_valid = !rst && output_valid;
        assign pixel_advance = !output_valid || write_ready;
        assign out_of_order = 1'b0;
        assign fault = failed_status != 0;
        always_comb begin
            select_req = pick_owner(prefer_worker, worker_req & ~pending_mask);
            failed_status = out_of_order ? 5'd31 : 0;
            for (int lane = WORKERS-1; lane >= 0; lane--) begin
                if (worker_done[lane] && worker_status[lane] != 0) failed_status = worker_status[lane];
                if (scale_fault[lane] || (worker_done[lane] && !norm_valid[lane] && scale_half[lane])) failed_status = 5'd31;
            end
        end

        `ifndef SYNTHESIS
        logic [WORKERS-1:0] served;
        always_ff @(posedge clk) begin
            if (rst || (start_ready && start_valid)) served <= '0;
            else if (mem_rsp_valid && mem_rsp_ready) served[mem_rsp_worker] <= 1'b1;
            if (!rst) begin
                if (mem_req_valid && mem_req_ready && mem_rsp_valid && mem_rsp_ready)
                    assert (request_pick != mem_rsp_worker);
                if (done_valid) assert (pending_mask == '0 && !request_held);
                if (mem_req_valid) assert (int'(request_pick) < WORKERS && !pending_mask[request_pick]);
                if (mem_rsp_valid) assert (int'(mem_rsp_worker) < WORKERS && pending_mask[mem_rsp_worker]);
                if (request_held) assert (mem_req_valid && request_pick == held_pick);
                if (done_valid && done_status == 0) assert (&served && pending_mask == '0 && !request_held);
            end
        end
        `endif
        for (genvar lane = 0; lane < WORKERS; lane++) begin : workers
            // Mirror the fault state on entry to DRAIN, hold it through
            // backpressure on COMPLETE, and clear on the accepting edge.
            // Only this lane's worker, converter and scaler use this copy.
            (* preserve, dont_merge, dont_retime *) logic discard_q;
            always_ff @(posedge clk) begin
                if (rst || (state == COMPLETE && done_ready)) discard_q <= 1'b0;
                else if (state == RUN && fault) discard_q <= 1'b1;
            end
            `ifndef SYNTHESIS
            always_ff @(posedge clk) if (!rst)
                assert (discard_q == (state == DRAIN || (state == COMPLETE && done_status != 0)));
            `endif
            wire worker_reset = codec_worker_rst[lane] || discard_q;
            assign worker_req_ready[lane] = state == RUN && mem_req_valid && mem_req_ready && request_pick == OWNER_BITS'(lane);
            // A same-cycle fault still suppresses ordered output immediately.
            // Up to one input per lane and one selected FIFO head can be
            // consumed on the fault edge; DRAIN discards these private tokens.
            // FIFO-head data must not feed back into upstream ready.
            // The 256-entry FIFO cannot flush during RUN. Its high used
            // bit detects full. Use the existing synchronous-release copy
            // for this lane so the global reset and start reduction stay
            // off the pixel and vertical IDCT ready chain.
            (* keep *) wire local_accept;
            assign local_accept = state == RUN && !codec_worker_rst[lane] &&
                                  !fifo_used[lane][8];
            assign scale_ready[lane] = local_accept;
            `ifndef SYNTHESIS
            always @(posedge clk) if (!rst) begin
                assert (codec_worker_rst[lane] == rst);
                assert (local_accept == (state == RUN && fifo_input_ready[lane]));
            end
            `endif
            p4v2_prores_nv12 lane_convert (
                .clk, .rst(worker_reset), .pixel_valid(worker_pixel_valid[lane]), .pixel_ready(worker_pixel_ready[lane]),
                .pixel_plane(worker_plane[lane]), .pixel_x(worker_x[lane]), .pixel_y(worker_y[lane]), .pixels(worker_pixels[lane]),
                .write_valid(norm_valid[lane]), .write_ready(norm_ready[lane]), .write_offset(), .write_count(norm_count[lane]),
                .write_data(norm_data[lane]), .write_plane(norm_plane[lane]), .write_x(norm_x[lane]), .write_y(norm_y[lane])
            );
            p4v2_prores_half_nv12_columns lane_scale (
                .clk, .rst(worker_reset), .clear_picture(start_valid && start_ready),
                .in_valid(norm_valid[lane]), .in_ready(norm_ready[lane]), .in_plane(norm_plane[lane]),
                .in_x(norm_x[lane]), .in_y(norm_y[lane]), .in_count(norm_count[lane]), .in_data(norm_data[lane]),
                .write_valid(scale_valid[lane]), .write_ready(scale_ready[lane]), .write_offset(scale_offset[lane]),
                .write_count(scale_count[lane]), .write_data(scale_data[lane]), .write_row(scale_row[lane]),
                .half_waiting(scale_half[lane]), .fault(scale_fault[lane])
            );
            always_ff @(posedge clk) begin
                if (worker_pixel_ready[lane]) begin
                    norm_slice[lane] <= worker_slice[lane];
                    norm_last[lane] <= worker_slice_last[lane];
                end
                if (norm_valid[lane] && norm_ready[lane] && norm_x[lane][0]) begin
                    scale_slice[lane] <= norm_slice[lane];
                    scale_last[lane] <= norm_last[lane];
                end
            end
            p4v2_prores_frame_decode_worker #(.WORKERS(WORKERS),.OVERLAP(OVERLAP), .WORKER_INDEX(lane)) worker (
                .clk, .rst(worker_reset), .start_valid(start_valid && start_ready), .start_ready(worker_start_ready[lane]),
                .frame_bytes, .mem_req_valid(worker_req[lane]), .mem_req_ready(worker_req_ready[lane]),
                .mem_req_offset(worker_req_offset[lane]), .mem_req_bytes(worker_req_bytes[lane]),
                .mem_req_span(worker_req_span[lane]),
                .mem_rsp_valid(state == RUN && pending_mask[lane] && mem_rsp_worker == OWNER_BITS'(lane) && mem_rsp_valid),
                .mem_rsp_ready(worker_rsp_ready[lane]), .mem_rsp_data, .mem_rsp_error,
                .pixel_valid(worker_pixel_valid[lane]), .pixel_ready(worker_pixel_ready[lane]),
                .pixel_plane(worker_plane[lane]), .pixel_x(worker_x[lane]), .pixel_y(worker_y[lane]),
                .pixels(worker_pixels[lane]), .pixel_slice(worker_slice[lane]), .pixel_slice_last(worker_slice_last[lane]),
                .done_valid(worker_done[lane]), .done_ready(done_valid && done_ready), .done_status(worker_status[lane])
            );
        end

        always_ff @(posedge clk) begin
            if (rst) begin
                state <= IDLE;
                pending_mask <= 0;
                request_held <= 0;
                prefer_worker <= 0;
                output_valid <= 0;
                done_status <= 0;
            end else begin
                if (mem_req_valid && mem_req_ready) begin
                    pending_mask[request_pick] <= 1;
                    request_held <= 0;
                    prefer_worker <= rotate_owner(request_pick, 1);
                end else if (mem_req_valid && !request_held) begin
                    request_held <= 1;
                    held_pick <= request_pick;
                    held_offset <= mem_req_offset;
                    held_bytes <= mem_req_bytes;
                    held_span <= mem_req_span;
                end
                if (mem_rsp_valid && mem_rsp_ready) pending_mask[mem_rsp_worker] <= 0;

                output_valid <= 0;
                case (state)
                    IDLE: if (start_valid && start_ready) begin
                        done_status <= 0;
                        state <= RUN;
                    end
                    RUN: if (fault) begin
                        done_status <= failed_status;
                        state <= DRAIN;
                    end else if ((&worker_done) && !(|norm_valid) && !(|scale_valid) && !(|fifo_nonempty) && !reservation_pending && !output_valid) begin
                        state <= COMPLETE;
                    end
                    DRAIN: if (!(|pending_mask) && !request_held && !output_valid) state <= COMPLETE;
                    COMPLETE: if (done_ready) state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule

// Single-clock bounded FIFO with registered synchronous RAM read and head bypass.
// Logical capacity DEPTH includes the head register. RAM contents are not reset.
module p4v2_scaled_sync_fifo #(
    parameter int WIDTH = 80,
    DEPTH = 256,
    ADDR_BITS = $clog2(DEPTH),
    parameter bit CAPTURE_BYPASS_EARLY = 1'b0
) (
    input logic clk, rst, flush,
    input logic in_valid,
    output logic in_ready,
    input logic [WIDTH-1:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [WIDTH-1:0] out_data,
    output logic [ADDR_BITS:0] used
);
    (* ramstyle = "M20K" *) logic [WIDTH-1:0] mem [DEPTH];
    logic [ADDR_BITS-1:0] rd, wr;
    logic [ADDR_BITS:0] ram_count;
    logic head_valid, head_is_ram;
    logic [WIDTH-1:0] ram_read_q, bypass_data;
    logic push, pop, read_ram, direct, write_ram;

    initial begin
        if (DEPTH < 2 || (DEPTH & (DEPTH-1)) != 0)
            $error("DEPTH must be power of two >=2");
    end

    assign used = ram_count + (ADDR_BITS+1)'(head_valid);
    assign out_valid = !rst && !flush && head_valid;
    assign out_data = head_is_ram ? ram_read_q : bypass_data;
    assign pop = out_valid && out_ready;
    assign in_ready = !rst && !flush && used < (ADDR_BITS+1)'(DEPTH);
    assign push = in_valid && in_ready;
    assign read_ram = !rst && !flush && (!head_valid || pop) && ram_count != 0;
    assign direct = push && (!head_valid || pop) && ram_count == 0;
    assign write_ram = push && !direct;

    if (CAPTURE_BYPASS_EARLY) begin : early_bypass
        (* preserve, dont_retime *) logic [WIDTH-1:0] bypass_lo, bypass_hi;
        logic selected_bank;

        assign bypass_data = selected_bank ? bypass_hi : bypass_lo;

        // The other bank can sample freely. Direct capture publishes it
        // on the same edge as the original bypass write.
        always_ff @(posedge clk) begin
            if (selected_bank) bypass_lo <= in_data;
            else bypass_hi <= in_data;
            if (rst || flush) selected_bank <= 0;
            else if (direct) selected_bank <= !selected_bank;
        end
    end else begin : direct_bypass
        always_ff @(posedge clk)
            if (!rst && !flush && direct) bypass_data <= in_data;
    end

    always_ff @(posedge clk) begin
        if (rst || flush) begin
            rd <= 0;
            wr <= 0;
            ram_count <= 0;
            head_valid <= 0;
            head_is_ram <= 0;
        end else begin
            if (read_ram) begin
                rd <= rd + 1'b1;
                head_valid <= 1;
                head_is_ram <= 1;
            end else if (direct) begin
                head_valid <= 1;
                head_is_ram <= 0;
            end else if (pop)
                head_valid <= 0;

            if (write_ram)
                wr <= wr + 1'b1;

            case ({write_ram, read_ram})
                2'b10: ram_count <= ram_count + 1'b1;
                2'b01: ram_count <= ram_count - 1'b1;
                default: ;
            endcase
        end
    end

    // Synchronous read and independent write ports, with no reset on RAM data.
    always_ff @(posedge clk) begin
        if (write_ram)
            mem[wr] <= in_data;
        if (read_ram)
            ram_read_q <= mem[rd];
    end
endmodule
