// SPDX-License-Identifier: GPL-2.0-only
// One C2H burst of at most 16 32-byte beats may own the asynchronous path.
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

    logic [4:0] core_remaining, mem_remaining;
    logic [6:0] core_id, mem_id;
    logic core_uncertain, mem_uncertain;
    logic descriptor_pending, mem_ar_valid;
    logic [63:0] held_address;
    logic [7:0] held_length;
    logic [6:0] held_id;
    wire ar_offer, ar_queue_ready, ar_queued, ar_stage, ar_take;
    wire r_offer, r_queue_ready, r_queued, r_take;
    wire [63:0] mem_address;
    wire [7:0] mem_length;
    wire [6:0] mem_arid, core_rid;
    wire [255:0] core_rdata;
    wire [1:0] core_rresp;
    wire core_rlast;
    wire [4:0] response_credits;
    wire queued_valid, queued_ready;
    wire [265:0] queued_payload;
    wire [4:0] request_beats = {1'b0, held_length[3:0]} + 5'd1;

    // Permit a push only from a new core burst. The active lease and number
    // of expected responses remain pinned until the final accepted R beat.
    // The local AR handshake irrevocably reserves this burst. A registered
    // valid and the matching payload drive the asynchronous pointer together.
    // No second command is eligible before the last return is accepted.
    (* preserve, dont_retime *) logic accepted_valid;
    logic [78:0] accepted_payload;
    wire core_eligible = core_reset_n && !core_uncertain && !accepted_valid && core_remaining == 0 &&
                         core_request.arlen[7:4] == 0;
    assign ar_offer = core_eligible && core_request.arvalid;
    assign ar_stage = ar_queued && !descriptor_pending && !mem_uncertain;
    assign ar_take = mem_ar_valid && mem_response.arready;
    assign r_offer = mem_reset_n && !mem_uncertain && mem_remaining != 0 && mem_response.rvalid;
    assign r_take = r_offer && r_queue_ready;
    wire core_r_take = core_response.rvalid && core_request.rready;
    wire core_ar_take = ar_offer && ar_queue_ready;
    wire core_bad_reply = core_rid != core_id || core_rresp != 0 || core_rlast != (core_remaining == 1);
    wire mem_bad_reply = mem_response.rid != mem_id || mem_response.rresp != 0 ||
                         mem_response.rlast != (mem_remaining == 1);

    always_ff @(posedge core_clk or negedge core_reset_n)
        if (!core_reset_n) accepted_valid <= 0;
        else if (ar_queue_ready) accepted_valid <= core_ar_take;
    always_ff @(posedge core_clk)
        if (!accepted_valid)
            accepted_payload <= {core_request.araddr, core_request.arlen, core_request.arid};

    native_stream_async_fifo #(.WIDTH(79), .DEPTH(2)) addresses (
        .w_clk(core_clk), .w_reset_n(core_reset_n), .w_valid(accepted_valid), .w_ready(ar_queue_ready),
        .w_data(accepted_payload),
        .w_credits(), .w_all_returned(), .r_clk(mem_clk), .r_reset_n(mem_reset_n),
        .r_valid(ar_queued), .r_ready(ar_stage), .r_data({mem_address, mem_length, mem_arid}), .r_available()
    );
    native_stream_async_fifo #(.WIDTH(266), .DEPTH(16)) responses (
        .w_clk(mem_clk), .w_reset_n(mem_reset_n), .w_valid(r_offer), .w_ready(r_queue_ready),
        .w_data({mem_response.rdata, mem_response.rid, mem_response.rresp, mem_response.rlast}),
        .w_credits(response_credits), .w_all_returned(), .r_clk(core_clk), .r_reset_n(core_reset_n),
        .r_valid(queued_valid), .r_ready(queued_ready), .r_data(queued_payload),
        .r_available()
    );

    // Decouple the 266-bit FIFO read port from the consumer's fill count
    // and response checks. Popping a FIFO word into this private stage
    // never retires a read. Exactly core_r_take advances core_remaining.
    // A bad response still pins the lease, including any prefetched beats.
    hawkeye_pr_read_buffer #(
        .WIDTH(266), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1), .REGISTER_OUTPUT(1'b1)
    ) response_slice (
        .clk(core_clk), .reset_n(core_reset_n),
        .input_valid(queued_valid), .input_ready(queued_ready), .input_payload(queued_payload),
        .output_valid(r_queued), .output_ready(core_r_take),
        .output_payload({core_rdata, core_rid, core_rresp, core_rlast}), .empty()
    );

    always_comb begin
        core_response = '0;
        core_response.arready = core_eligible && ar_queue_ready;
        core_response.rvalid = r_queued && core_remaining != 0 && !core_uncertain;
        {core_response.rdata, core_response.rid, core_response.rresp, core_response.rlast} =
            {core_rdata, core_rid, core_rresp, core_rlast};
        mem_request = '0;
        mem_request.arvalid = mem_ar_valid;
        {mem_request.araddr, mem_request.arlen, mem_request.arid} = {held_address, held_length, held_id};
        mem_request.rready = mem_reset_n && !mem_uncertain && mem_remaining != 0 && r_queue_ready;
    end

    // AR can be accepted only while the prior count is zero.
    always_ff @(posedge core_clk)
        if (core_remaining == 0) core_id <= core_request.arid;

    always_ff @(posedge core_clk or negedge core_reset_n) begin
        if (!core_reset_n) begin
            core_remaining <= 0;

            core_uncertain <= 0;
        end else if (core_ar_take) begin
            core_remaining <= {1'b0, core_request.arlen[3:0]} + 5'd1;

        end else if (core_r_take) begin
            // A bad reply quarantines this path through reset; the private
            // count is no longer externally visible or eligible for reuse.
            core_remaining <= core_remaining - 5'd1;
            if (core_bad_reply) core_uncertain <= 1;
        end
    end

    always_ff @(posedge mem_clk or negedge mem_reset_n) begin
        if (!mem_reset_n) begin
            mem_remaining <= 0;
            mem_id <= 0;
            mem_uncertain <= 0;
            descriptor_pending <= 0;
            mem_ar_valid <= 0;
        end else begin
            if (ar_stage) begin
                {held_address, held_length, held_id} <= {mem_address, mem_length, mem_arid};
                descriptor_pending <= 1;
            end
            // Admit a complete burst before presenting it to the shared arbiter.
            // A presented address remains stable until the arbiter accepts it.
            if (descriptor_pending && !mem_ar_valid && !mem_uncertain && !mem_response.rvalid &&
                mem_remaining == 0 && response_credits >= request_beats)
                mem_ar_valid <= 1;
            if (ar_take) begin
                descriptor_pending <= 0;
                mem_ar_valid <= 0;
                mem_remaining <= request_beats;
                mem_id <= held_id;
            end
            // Forward an offending reply unchanged while its successors
            // stay isolated. A locked AR still obeys its handshake.
            if (r_take && !mem_bad_reply) mem_remaining <= mem_remaining - 5'd1;
            if ((r_take && mem_bad_reply) || (mem_response.rvalid && mem_remaining == 0))
                mem_uncertain <= 1;
        end
    end
endmodule
