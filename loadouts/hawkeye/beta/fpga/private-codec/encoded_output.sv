// Opt-in private egress boundary. The exact 85b writer and production stage
// remain unchanged; the integrated caller must preserve its DDR arbitration.
module p4_explicit_encoded_output (
    input logic clk, memory_clk, rst,
    input logic offer_valid,
    output logic offer_ready, offer_rejected,
    input logic [1:0] offer_slot, owner_slot,
    input hawkeye_frame_pkg::frame_tag_t offer_tag, owner_tag,
    input logic [31:0] offer_nonce, owner_nonce,
    input logic [32:0] offer_output_donor,
    input logic owner_valid,

    input logic [1:0] source_slot,
    input hawkeye_frame_pkg::frame_tag_t source_tag,
    input logic [31:0] source_nonce,
    input logic byte_valid, byte_last,
    output logic byte_ready, source_rejected,
    input logic [31:0] byte_data,
    input logic [2:0] byte_count,
    input logic source_terminal_valid,
    output logic source_terminal_ready,
    input logic [7:0] source_status,

    output logic result_valid,
    input logic result_ready,
    output logic [1:0] result_slot,
    output hawkeye_frame_pkg::frame_tag_t result_tag,
    output logic [31:0] result_nonce,
    output logic [7:0] result_status,
    output logic [22:0] result_bytes,
    output logic [32:0] result_output_donor,

    output logic [2:0] leased,
    input logic release_valid, release_fenced,
    input logic [1:0] release_slot,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    input logic [31:0] release_nonce,
    output logic release_accepted,

    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid
);
    import hawkeye_frame_pkg::*;
    typedef struct packed {
        logic [1:0] slot;
        frame_tag_t tag;
        logic [31:0] nonce;
    } owner_t;
    logic codec_rst, memory_rst, map_ok, correct_offer, duplicate_tag;
    logic active, terminal_seen;
    logic [7:0] terminal_status;
    owner_t held_owner;
    frame_tag_t lease_tags[3];
    logic [31:0] lease_nonces[3];
    logic [63:0] mapped_output;
    logic matches_source, writer_start_ready, writer_done, complete;
    logic [7:0] writer_status;
    logic [22:0] writer_bytes;
    logic word_in_ready, buffered_word_valid, buffered_last, writer_ready, word_empty;
    logic [31:0] buffered_word;
    logic [2:0] buffered_count;
    logic c_awvalid, c_awready, c_wvalid, c_wready, c_bvalid, c_bready;
    logic [32:0] c_awaddr;
    logic [255:0] c_wdata;
    logic [31:0] c_wstrb;
    logic [1:0] c_bresp;
    logic [6:0] c_bid;
    logic staged_bvalid, staged_bready;
    logic [8:0] staged_b;
    localparam logic [7:0] BAD_TERMINAL = 8'hf0;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec (.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory (.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    p4_codec_slot_map #(.BANK_BASE(64'h102000000)) donor_map (
        .slot(offer_slot), .valid(map_ok), .packet(), .scratch_y(), .scratch_uv(), .encoded(mapped_output));
    always_comb begin
        duplicate_tag = 0;
        for (int i = 0; i < 3; i++)
            if (leased[i] && lease_tags[i] == offer_tag) duplicate_tag = 1;
    end
    assign correct_offer = map_ok && owner_valid && offer_slot == owner_slot &&
                           offer_tag == owner_tag && offer_nonce == owner_nonce && offer_nonce != 0 &&
                           mapped_output == {31'd0, offer_output_donor} &&
                           !duplicate_tag && offer_nonce > lease_nonces[offer_slot] &&
                           (lease_nonces[offer_slot] == 0 ||
                            offer_tag.persona_epoch != lease_tags[offer_slot].persona_epoch ||
                            offer_tag.stream_epoch != lease_tags[offer_slot].stream_epoch ||
                            offer_tag.sequence_id > lease_tags[offer_slot].sequence_id);
    assign offer_ready = !codec_rst && !active && !result_valid && correct_offer &&
                         !leased[offer_slot] && writer_start_ready;
    assign offer_rejected = !codec_rst && offer_valid && !correct_offer;
    assign matches_source = {source_slot,source_tag,source_nonce} == held_owner;
    assign byte_ready = !codec_rst && active && !terminal_seen && matches_source && word_in_ready;
    assign source_terminal_ready = !codec_rst && active && !terminal_seen && matches_source;
    assign source_rejected = !codec_rst && active && !matches_source && (byte_valid || source_terminal_valid);

    hawkeye_pr_read_buffer #(.WIDTH(36),.PARITY_STORAGE(1'b1)) stage_encoder_words (
        .clk, .reset_n(!codec_rst),
        .input_valid(byte_valid && active && !terminal_seen && matches_source), .input_ready(word_in_ready),
        .input_payload({byte_last,byte_count,byte_data}),
        .output_valid(buffered_word_valid), .output_ready(writer_ready),
        .output_payload({buffered_last,buffered_count,buffered_word}), .empty(word_empty)
    );
    assign complete = active && writer_done && terminal_seen;
    p4v2_hawkeye_pcm_word_egress_writer writer (
        .clk, .rst(codec_rst), .start_valid(offer_valid && offer_ready), .start_ready(writer_start_ready),
        .output_base(offer_output_donor), .cancel(1'b0), .byte_valid(buffered_word_valid), .byte_last(buffered_last),
        .byte_ready(writer_ready), .byte_data(buffered_word), .byte_count(buffered_count),
        .source_done(terminal_seen && word_empty), .source_status(terminal_status),
        .done_valid(writer_done), .done_ready(complete), .done_status(writer_status), .done_bytes(writer_bytes),
        .awvalid(c_awvalid), .awready(c_awready), .wvalid(c_wvalid), .wready(c_wready),
        .awaddr(c_awaddr), .wdata(c_wdata), .wstrb(c_wstrb), .bvalid(c_bvalid), .bready(c_bready), .bresp(c_bresp), .bid(c_bid)
    );

    // A one-entry memory-clock elastic register isolates the asynchronous
    // FIFO RAM output from the following arbitration and write pipeline.
    logic aw_fifo_valid, aw_fifo_ready, aw_stage_valid;
    logic [32:0] aw_fifo_addr, aw_stage_addr;
    p4v2_surface_axi_channel #(.WIDTH(33),.DEPTH(4)) aw_queue (
        .s_clk(clk),.s_rst(codec_rst),.s_valid(c_awvalid),.s_ready(c_awready),.s_data(c_awaddr),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(aw_fifo_valid),.m_ready(aw_fifo_ready),.m_data(aw_fifo_addr));
    assign aw_fifo_ready = !memory_rst && (!aw_stage_valid || awready);
    assign awvalid = !memory_rst && aw_stage_valid;
    assign awaddr = aw_stage_addr;
    always_ff @(posedge memory_clk) begin
        if (memory_rst) aw_stage_valid <= 1'b0;
        else if (aw_fifo_ready) begin
            aw_stage_valid <= aw_fifo_valid;
            if (aw_fifo_valid) aw_stage_addr <= aw_fifo_addr;
        end
    end
    p4v2_surface_axi_channel #(.WIDTH(288),.DEPTH(8)) w_queue (
        .s_clk(clk),.s_rst(codec_rst),.s_valid(c_wvalid),.s_ready(c_wready),.s_data({c_wstrb,c_wdata}),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(wvalid),.m_ready(wready),.m_data({wstrb,wdata}));
    hawkeye_pr_read_buffer #(.WIDTH(9),.PARITY_STORAGE(1'b1)) stage_b (
        .clk(memory_clk),.reset_n(!memory_rst),.input_valid(bvalid),.input_ready(bready),
        .input_payload({bid,bresp}),.output_valid(staged_bvalid),.output_ready(staged_bready),
        .output_payload(staged_b),.empty());
    p4v2_surface_axi_channel #(.WIDTH(9),.DEPTH(32)) b_queue (
        .s_clk(memory_clk),.s_rst(memory_rst),.s_valid(staged_bvalid),.s_ready(staged_bready),.s_data(staged_b),
        .m_clk(clk),.m_rst(codec_rst),.m_valid(c_bvalid),.m_ready(c_bready),.m_data({c_bid,c_bresp}));
    assign awid = 7'd3;

    assign {result_slot,result_tag,result_nonce} = held_owner;
    assign release_accepted = !codec_rst && release_valid && release_fenced && release_slot < 3 &&
                              leased[release_slot] && !(result_valid && held_owner.slot == release_slot) &&
                              lease_tags[release_slot] == release_tag && lease_nonces[release_slot] == release_nonce;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            active <= 0;
            terminal_seen <= 0;
            terminal_status <= 0;
            result_valid <= 0;
            result_status <= 0;
            result_bytes <= 0;
            result_output_donor <= 0;
            held_owner <= '0;
            leased <= 0;
            for (int i=0; i<3; i++) begin
                lease_tags[i] <= '0;
                lease_nonces[i] <= 0;
            end
        end else begin
            if (offer_valid && offer_ready) begin
                active <= 1;
                held_owner <= '{offer_slot,offer_tag,offer_nonce};
                lease_tags[offer_slot] <= offer_tag;
                lease_nonces[offer_slot] <= offer_nonce;
                result_output_donor <= offer_output_donor;
                terminal_seen <= 0;
                terminal_status <= 0;
            end
            if (source_terminal_valid && source_terminal_ready) begin
                terminal_seen <= 1;
                terminal_status <= source_status;
            end
            if (complete) begin
                active <= 0;
                result_valid <= 1;
                result_bytes <= writer_status == 0 && writer_bytes != 0 && writer_bytes <= 23'h4c0000 ?
                                writer_bytes : 23'd0;
                result_status <= writer_status != 0 ? writer_status :
                                 writer_bytes == 0 || writer_bytes > 23'h4c0000 ? BAD_TERMINAL : 8'd0;
                if (writer_status == 0 && writer_bytes != 0 && writer_bytes <= 23'h4c0000)
                    leased[held_owner.slot] <= 1;
            end
            if (result_valid && result_ready)
                result_valid <= 0;
            if (release_accepted)
                leased[release_slot] <= 0;
        end
    end
endmodule
