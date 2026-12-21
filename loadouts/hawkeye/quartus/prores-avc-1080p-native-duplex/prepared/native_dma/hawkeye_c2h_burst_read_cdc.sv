// SPDX-License-Identifier: GPL-2.0-only
// One C2H burst of at most eight 32-byte beats may own the asynchronous path.
module hawkeye_c2h_burst_read_cdc (
    input logic core_clk, mem_clk, reset_n,
    input hawkeye_mem_pkg::mem_request_t core_request,
    output hawkeye_mem_pkg::mem_response_t core_response,
    output hawkeye_mem_pkg::mem_request_t mem_request,
    input hawkeye_mem_pkg::mem_response_t mem_response
);
    (* ASYNC_REG = "TRUE", preserve *) logic [1:0] core_reset_sync, mem_reset_sync;
    wire core_reset_n = core_reset_sync[1];
    wire mem_reset_n = mem_reset_sync[1];
    always_ff @(posedge core_clk or negedge reset_n)
        if (!reset_n) core_reset_sync <= 0;
        else core_reset_sync <= {core_reset_sync[0], 1'b1};
    always_ff @(posedge mem_clk or negedge reset_n)
        if (!reset_n) mem_reset_sync <= 0;
        else mem_reset_sync <= {mem_reset_sync[0], 1'b1};

    logic [3:0] core_remaining, mem_remaining;
    logic [6:0] core_id, mem_id;
    logic core_uncertain, mem_uncertain, mem_ar_locked;
    wire ar_offer, ar_queue_ready, ar_queued, ar_take;
    wire r_offer, r_queue_ready, r_queued, r_take;
    wire [63:0] mem_address;
    wire [7:0] mem_length;
    wire [6:0] mem_arid, core_rid;
    wire [255:0] core_rdata;
    wire [1:0] core_rresp;
    wire core_rlast;
    wire [3:0] response_credits;
    wire [3:0] request_beats = {1'b0, mem_length[2:0]} + 4'd1;

    // Permit a push only from a new core burst. The active lease and number
    // of expected responses remain pinned until the final accepted R beat.
    wire core_eligible = core_reset_n && !core_uncertain && core_remaining == 0 &&
                         core_request.arlen[7:3] == 0;
    assign ar_offer = core_eligible && core_request.arvalid;
    assign ar_take = mem_request.arvalid && mem_response.arready;
    assign r_offer = mem_reset_n && !mem_uncertain && mem_remaining != 0 && mem_response.rvalid;
    assign r_take = r_offer && r_queue_ready;
    wire core_r_take = core_response.rvalid && core_request.rready;
    wire core_ar_take = ar_offer && ar_queue_ready;
    wire core_bad_reply = core_rid != core_id || core_rresp != 0 || core_rlast != (core_remaining == 1);
    wire mem_bad_reply = mem_response.rid != mem_id || mem_response.rresp != 0 ||
                         mem_response.rlast != (mem_remaining == 1);

    native_stream_async_fifo #(.WIDTH(79), .DEPTH(2)) addresses (
        .w_clk(core_clk), .w_reset_n(core_reset_n), .w_valid(ar_offer), .w_ready(ar_queue_ready),
        .w_data({core_request.araddr, core_request.arlen, core_request.arid}),
        .w_credits(), .w_all_returned(), .r_clk(mem_clk), .r_reset_n(mem_reset_n),
        .r_valid(ar_queued), .r_ready(ar_take), .r_data({mem_address, mem_length, mem_arid}), .r_available()
    );
    native_stream_async_fifo #(.WIDTH(266), .DEPTH(8)) responses (
        .w_clk(mem_clk), .w_reset_n(mem_reset_n), .w_valid(r_offer), .w_ready(r_queue_ready),
        .w_data({mem_response.rdata, mem_response.rid, mem_response.rresp, mem_response.rlast}),
        .w_credits(response_credits), .w_all_returned(), .r_clk(core_clk), .r_reset_n(core_reset_n),
        .r_valid(r_queued), .r_ready(core_r_take), .r_data({core_rdata, core_rid, core_rresp, core_rlast}),
        .r_available()
    );

    always_comb begin
        core_response = '0;
        core_response.arready = core_eligible && ar_queue_ready;
        core_response.rvalid = r_queued && core_remaining != 0 && !core_uncertain;
        {core_response.rdata, core_response.rid, core_response.rresp, core_response.rlast} =
            {core_rdata, core_rid, core_rresp, core_rlast};
        mem_request = '0;
        // Reserve return capacity for the complete burst before issuing AR.
        // With no prior memory-side debt, this credit cannot retreat while AR stalls.
        mem_request.arvalid = ar_queued && (mem_ar_locked ||
                              (!mem_uncertain && !mem_response.rvalid && mem_remaining == 0 &&
                               response_credits >= request_beats));
        {mem_request.araddr, mem_request.arlen, mem_request.arid} = {mem_address, mem_length, mem_arid};
        mem_request.rready = mem_reset_n && !mem_uncertain && mem_remaining != 0 && r_queue_ready;
    end

    always_ff @(posedge core_clk or negedge core_reset_n) begin
        if (!core_reset_n) begin
            core_remaining <= 0;
            core_id <= 0;
            core_uncertain <= 0;
        end else if (core_ar_take) begin
            core_remaining <= {1'b0, core_request.arlen[2:0]} + 4'd1;
            core_id <= core_request.arid;
        end else if (core_r_take) begin
            if (core_bad_reply) core_uncertain <= 1;
            else core_remaining <= core_remaining - 4'd1;
        end
    end

    always_ff @(posedge mem_clk or negedge mem_reset_n) begin
        if (!mem_reset_n) begin
            mem_remaining <= 0;
            mem_id <= 0;
            mem_uncertain <= 0;
            mem_ar_locked <= 0;
        end else begin
            if (ar_take) begin
                mem_ar_locked <= 0;
                mem_remaining <= request_beats;
                mem_id <= mem_arid;
            end else if (mem_request.arvalid) begin
                mem_ar_locked <= 1;
            end
            // Forward an offending reply unchanged while its successors
            // stay isolated. A locked AR still obeys its handshake.
            if (r_take && !mem_bad_reply) mem_remaining <= mem_remaining - 4'd1;
            if ((r_take && mem_bad_reply) || (mem_response.rvalid && mem_remaining == 0))
                mem_uncertain <= 1;
        end
    end
endmodule
