    // The PCIe command and memory descriptor transfer on the same clock.
    // Invalid descriptors are rejected locally without opening a generation.
    wire descriptor_ok = frame_mode == 0 && capture_ticks == 0 &&
                         frame_id[63:62] == 0 && frame_id[58:57] == 0 &&
                         (frame_id[61] || (have_last && last_size == frame_id[56]));
    wire submit = frame_valid && frame_ready && descriptor_ok;
    wire commit_ready, commit_done, store_busy;
    wire [31:0] starvation, write_stalls, drain_wait;
    wire [17:0] reads_consumed, writes_accepted;
    wire [127:0] read_check, write_check;
    logic [127:0] last_check;
    logic checks_ok;
    wire publish = state == VALIDATE && run && checks_ok && !prefix_active;
    wire [7:0] error_code;
    wire committed_valid, committed_bank;
    wire [2:0] committed_profile;
    wire [31:0] generation, prior_beats, verify_beats, write_beats;
    wire [31:0] prior_bursts, verify_bursts, write_bursts, write_replies;
    wire [31:0] read_wait, write_wait, max_first_latency;
    wire [6:0] max_prefetch, max_gather;
    wire [31:0] fifo_hold, fifo_empty, first_latency;
    wire latency_valid, latency_verify;
    // Unmodified AXI-domain counters. They cross into the PCIe registers
    // only through the ddr_stats snapshot FIFO at the requester.
    assign ddr_snapshot = {write_wait, read_wait, max_first_latency, write_replies,
                           verify_beats, write_beats, prior_beats, generation};
    last_axi memory (
        .codec_clk(clk), .axi_clk, .reset_n(ddr_reset_n), .trained(ddr_trained),
        .frame_valid(submit), .frame_ready(store_ready), .key(frame_id[61]),
        .profile(frame_id[58:56]), .abort_frame(store_busy && (reset || fault || bad)),
        .commit_valid(publish), .commit_ready, .commit_done, .busy(store_busy), .fault(ddr_fault),
        .rd_ready,.wr_valid,.wr_data,.rd_data,.rd_valid,.wr_ready,.drained,
        .starvation,.write_stalls,.drain_wait,.reads_consumed,.writes_accepted,
        .read_check,.write_check,.error_code,.committed_valid,.committed_bank,
        .committed_profile,.generation,.prior_beats,.verify_beats,.write_beats,
        .prior_bursts,.verify_bursts,.write_bursts,.write_replies,.read_wait,.write_wait,
        .max_first_latency,.max_prefetch,.max_gather,.fifo_hold,.fifo_empty,
        .first_latency,.latency_valid,.latency_verify,
        // AXI_CONNECTIONS
    );
