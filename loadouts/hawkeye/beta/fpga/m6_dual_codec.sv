// Two unmodified three-slot regions behind a single, ordered file queue.
// The host-side contract is reserve, finish all packet writes, commit, read
// the head only after its fence and finally ACK after the last host copy.
module m6_dual_codec import hawkeye_frame_pkg::*; import p4_three_slot_lease_pkg::*; import hawkeye_mem_pkg::*; (
    input logic clk, memory_clk, memory_reset_n, rst, control_admit, memory_admit, quarantined,
    input logic [31:0] persona_epoch, stream_epoch,
    input logic reserve, output logic can_reserve,
    input frame_tag_t in_tag, input logic [31:0] in_bytes,
    output logic [2:0] in_slot, output logic [63:0] in_addr,
    input logic uploaded, input logic [2:0] uploaded_slot, input frame_tag_t uploaded_tag,
    output logic commit_ok,
    output logic out_valid, output logic [2:0] out_slot,
    output frame_tag_t out_tag, output logic [31:0] out_bytes, output logic [63:0] out_addr,
    input logic ack, input logic [2:0] ack_slot, input frame_tag_t ack_tag, output logic ack_ok,
    output logic [5:0] occupied, output logic fault, output logic mem_fault,
    output mem_request_t scratch_req[2], input mem_response_t scratch_rsp[2],
    output mem_request_t bank_req, input mem_response_t bank_rsp, output logic bank_idle
);
    // Slot ID = {local slot (0..2), lane}. Keep the two original maps intact.
    localparam logic [63:0] LANE_STRIDE = 64'h0400_0000;
    typedef enum logic [2:0] {FREE, LOADING, READY, RUNNING, FENCED} phase_t;
    phase_t phase[6];
    frame_tag_t tags[6];
    logic [31:0] bytes[6], produced[6];
    logic [2:0] tail, head;
    logic [31:0] expected;
    logic [1:0] local_next[2];
    logic [1:0] issue, accept, fence, good, fenced_match, released, failed, lane_memory_fault;
    owner_t offer[2], result[2], returned;
    logic [31:0] lengths[2];
    logic [2:0] idx[2], finished[2];
    logic malformed, poison;
    mem_request_t req[2];
    mem_response_t rsp[2], readback, writeback;
    logic unused_a, unused_b;
    logic [63:0] packet, encoded;
    p4_codec_slot_map input_map (.slot(tail[2:1]), .valid(unused_a), .packet,
        .scratch_y(), .scratch_uv(), .encoded());
    p4_codec_slot_map output_map (.slot(head[2:1]), .valid(unused_b), .encoded,
        .scratch_y(), .scratch_uv(), .packet());
    function automatic logic [2:0] advance(input logic [2:0] n);
        return n == 5 ? 0 : n + 3'd1;
    endfunction
    // Compute payload comparisons independently. Keep poison and all live
    // failures on the final handshake, with no extra fault latency.
    (* keep *) wire external_fault, host_permit;
    (* keep *) wire reserve_match, commit_match, ack_match;
    assign external_fault = quarantined || |failed;
    assign fault = poison || external_fault;
    assign host_permit = !rst && control_admit && !fault;
    assign can_reserve = host_permit && reserve_match;
    assign reserve_match = phase[tail] == FREE && unused_a &&
        in_tag.persona_epoch == persona_epoch && in_tag.stream_epoch == stream_epoch &&
        in_tag.sequence_id == expected && expected <= 32'hffffffe0 &&
        in_bytes >= 36 && in_bytes <= 32'h003fff80;
    assign in_slot = tail;
    assign in_addr = packet + (tail[0] ? LANE_STRIDE : 0);
    assign commit_ok = host_permit && commit_match;
    assign commit_match = uploaded && uploaded_slot < 6 &&
        phase[uploaded_slot] == LOADING && tags[uploaded_slot] == uploaded_tag;
    assign out_valid = host_permit && unused_b && phase[head] == FENCED;
    assign out_slot = head;
    assign out_tag = tags[head];
    assign out_bytes = produced[head];
    assign out_addr = encoded + (head[0] ? LANE_STRIDE : 0);
    // exact_ack validates the registered ACK against the stored tag.
    // Compute the lease nonce in parallel with that check.
    assign returned = '{slot:head[2:1],tag:ack_tag};
    assign ack_match = ack && ack_slot == head && ack_tag == out_tag;
    wire exact_ack = out_valid && ack_match;
    assign ack_ok = exact_ack && released[head[0]];
    assign malformed = |(fence & ~(good & fenced_match));
    for (genvar k=0; k<6; k++) assign occupied[k] = phase[k] != FREE;
    for (genvar lane=0; lane<2; lane++) begin: engines
        assign idx[lane] = {local_next[lane], lane[0]};
        // The LOADING edge precedes READY. Capture the stored tuple while
        // waiting for commit, before lease validation and packet launch.
        // An accepted command makes decode_active high for at least one
        // cycle. Use that cycle to refresh the next slot without a bubble.
        (* preserve, dont_retime *) owner_t dispatch_q;
        (* preserve, dont_retime *) logic [23:0] length_q;
        logic armed_q;
        always_ff @(posedge clk) begin
            dispatch_q <= '{slot:local_next[lane],tag:tags[idx[lane]]};
            length_q <= bytes[idx[lane]][23:0];
            if (rst || issue[lane]) armed_q <= 1'b0;
            else armed_q <= phase[idx[lane]] == LOADING || phase[idx[lane]] == READY;
        end
        assign offer[lane] = dispatch_q;
        assign issue[lane] = !rst && control_admit && !poison && armed_q &&
                             phase[idx[lane]] == READY && accept[lane];
        `ifndef SYNTHESIS
        always @(posedge clk) if (!rst && phase[idx[lane]] == READY) begin
            if (armed_q) begin
                assert (offer[lane].slot == local_next[lane]);
                assert (offer[lane].tag == tags[idx[lane]]);
                assert ({8'd0,length_q} == bytes[idx[lane]]);
            end else begin
                assert (!accept[lane]);
            end
        end
        `endif
        assign finished[lane] = {result[lane].slot, lane[0]};
        assign fenced_match[lane] = result[lane].slot < 3 &&
            phase[finished[lane]] == RUNNING && tags[finished[lane]] == result[lane].tag &&
            lengths[lane] > 0 && lengths[lane] <= 32'h004c0000;
        p4_v2_codec_region #(.BANK_OFFSET(lane == 0 ? 64'd0 : LANE_STRIDE)) core (
            .clk, .memory_clk, .memory_reset_n, .memory_admit, .rst, .quiesce(1'b0),
            .persona_epoch, .stream_epoch, .submit(issue[lane]), .submit_owner(offer[lane]),
            .codec_length({8'd0,length_q}), .submit_ready(accept[lane]),
            .fence_valid(fence[lane]), .fence_ok(good[lane]), .fence_owner(result[lane]),
            .fence_bytes(lengths[lane]), .fence_ready(fence[lane] && fenced_match[lane] && control_admit && !fault),
            .release_valid(exact_ack && head[0]==lane[0]), .release_owner(returned),
            .release_accepted(released[lane]), .output_leases(), .quiesced(), .fault(failed[lane]), .memory_fault(lane_memory_fault[lane]),
            .scratch_req(scratch_req[lane]),.scratch_rsp(scratch_rsp[lane]),
            .codec_base_request(req[lane]), .codec_base_response(rsp[lane]));
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            tail<=0; head<=0; expected<=0; poison<=0;
            for (int i=0;i<6;i++) phase[i]<=FREE;
            for (int l=0;l<2;l++) local_next[l]<=0;
        end else begin
            if (quarantined || malformed || |failed || (exact_ack && !ack_ok)) poison<=1;
            if (reserve && can_reserve) begin
                phase[tail]<=LOADING; tags[tail]<=in_tag; bytes[tail]<=in_bytes;
                tail<=advance(tail); expected<=expected+1;
            end
            if (commit_ok) phase[uploaded_slot]<=READY;
            for (int l=0;l<2;l++) begin
                if (issue[l]) begin
                    phase[idx[l]]<=RUNNING;
                    local_next[l]<=local_next[l]==2 ? 0 : local_next[l]+2'd1;
                end
                if (fence[l] && good[l] && fenced_match[l] && control_admit && !fault) begin
                    phase[finished[l]]<=FENCED;
                    produced[finished[l]]<=lengths[l];
                end
            end
            if (ack_ok) begin phase[head]<=FREE; head<=advance(head); end
        end
    end
    // The second arbiter input uses separate return structures for R and B.
    // It tracks original lane-local IDs and restores them on every response.
    always_comb begin
        rsp[1]=readback;
        rsp[1].awready=writeback.awready;
        rsp[1].wready=writeback.wready;
        rsp[1].bvalid=writeback.bvalid;
        rsp[1].bresp=writeback.bresp;
        rsp[1].bid=writeback.bid;
    end
    wire join_fault;
    assign mem_fault = join_fault || |lane_memory_fault;
    hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(16), .REGISTER_BASE_READ_OUTPUT(1'b1), .CACHE_DIRECT_READ_ID(1'b1)) join_bank (
        .clk(memory_clk), .reset_n(memory_reset_n), .admit(memory_admit),
        .base_request(req[0]), .base_response(rsp[0]),
        .upload_request(req[1]), .upload_response(writeback),
        .download_request(req[1]), .download_response(readback),
        .memory_request(bank_req), .memory_response(bank_rsp),
        .idle(bank_idle), .protocol_fault(join_fault), .base_read_empty());
endmodule
