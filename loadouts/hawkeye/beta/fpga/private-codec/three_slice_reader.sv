// Opt-in three-slice reader with exact 85b lane readers, mailbox and sample CDC.
// Legacy p4v2_prores_memory_pcm and p4v2_dual_slice_reader ports remain unchanged.
module p4_explicit_three_slice_reader (
    input logic clk, memory_clk, rst,
    input logic submit_valid,
    output logic submit_ready, submit_rejected,
    input logic [1:0] submit_slot, owner_slot,
    input hawkeye_frame_pkg::frame_tag_t submit_tag, owner_tag,
    input logic [31:0] submit_nonce, owner_nonce,
    input logic owner_valid,
    input logic [32:0] submit_y, submit_uv,
    input logic [31:0] submit_pitch,
    output logic active, fault,
    output logic release_valid,
    input logic release_ready,
    output logic [1:0] release_slot,
    output hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic [31:0] release_nonce,
    output logic [2:0] sample_valid,
    input logic [2:0] sample_ready,
    output logic [2:0][31:0] sample_data,
    output logic [2:0] sample_last,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [255:0] rdata
);
    import hawkeye_frame_pkg::*;
    localparam logic [21:0] LANE0_BYTES = 22'd1152000, LANE1_BYTES = 22'd1105920, LANE2_BYTES = 22'd875520;
    localparam logic [21:0] TOTAL_BYTES = LANE0_BYTES + LANE1_BYTES + LANE2_BYTES;
    typedef struct packed {
        logic [1:0] slot;
        frame_tag_t tag;
        logic [31:0] nonce;
    } owner_t;
    typedef struct packed {
        owner_t owner;
        logic [32:0] y, uv;
        logic [31:0] pitch;
    } command_t;
    typedef struct packed {
        owner_t owner;
        logic [21:0] bytes;
        logic [7:0] status;
    } terminal_t;

    command_t source_cmd, mem_cmd;
    owner_t saved_owner, mem_owner;
    terminal_t terminal_to_cdc, terminal_from_cdc;
    frame_tag_t terminal_tag_for_cdc;
    logic codec_rst, memory_rst, host_up, memory_up;
    logic cdc_submit_ready, mem_submit, mem_ready, mem_done, mem_done_ready, host_done;
    logic cdc_submit_valid, submit_ok, start_memory, terminal_seen;
    logic [21:0] mem_bytes;
    logic [7:0] mem_status;
    logic early_error;
    logic map_ok;
    logic [63:0] expect_y, expect_uv;
    logic [2:0] produced, accepted, pixel_final, queued_valid, queued_ready;
    logic [2:0][31:0] pixel;
    logic [2:0][32:0] queued_data, host_samples;
    logic [2:0] host_pixels, host_ready, host_fire, lane_closed, invalid_token;
    logic [21:0] lane_bytes[3];

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    p4_codec_slot_map #(.BANK_BASE(64'h102000000)) donor_map (
        .slot(submit_slot), .valid(map_ok), .packet(), .scratch_y(expect_y), .scratch_uv(expect_uv), .encoded());

    assign submit_ok = map_ok && owner_valid && submit_slot == owner_slot && submit_tag == owner_tag &&
                       submit_nonce != 0 && submit_nonce == owner_nonce &&
                       {31'd0, submit_y} == expect_y && {31'd0, submit_uv} == expect_uv && submit_pitch == 1920;
    assign cdc_submit_valid = !codec_rst && !active && !fault && submit_ok && submit_valid;
    assign submit_ready = !codec_rst && !active && !fault && submit_ok && cdc_submit_ready;
    assign submit_rejected = !codec_rst && submit_valid && !submit_ok;
    assign source_cmd = '{'{submit_slot, submit_tag, submit_nonce}, submit_y, submit_uv, submit_pitch};
    assign start_memory = !memory_rst && memory_up && mem_submit && mem_ready;

    // Hold the accepted command identity in the memory domain through the
    // actual reader terminal and return it in the completion CDC payload.
    always_ff @(posedge memory_clk)
        if (memory_rst) mem_owner <= '0;
        else if (start_memory) mem_owner <= mem_cmd.owner;

    assign terminal_tag_for_cdc = mem_owner.tag;
    assign terminal_to_cdc = '{'{mem_owner.slot, terminal_tag_for_cdc, mem_owner.nonce}, mem_bytes,
                               early_error && mem_status == 0 ? 8'hf1 : mem_status};

    p4v2_packet_cdc #(.CMD_BITS($bits(command_t)),.COMPLETION_BITS($bits(terminal_t))) reader_mailbox (
        .host_clk(clk), .codec_clk(memory_clk), .flush_async(rst), .host_active(host_up), .codec_active(memory_up),
        .host_submit_valid(cdc_submit_valid), .host_submit_ready(cdc_submit_ready), .host_submit_data(source_cmd),
        .codec_submit_valid(mem_submit), .codec_submit_ready(mem_ready && !memory_rst), .codec_submit_data(mem_cmd),
        .codec_done_valid(mem_done), .codec_done_ready(mem_done_ready), .codec_done_data(terminal_to_cdc),
        .host_done_valid(host_done), .host_done_ready(active && !terminal_seen), .host_done_data(terminal_from_cdc));

    logic [2:0] lane_command_ready,lane_done,lane_arvalid,lane_arready,lane_rvalid,lane_rready,lane_error;
    logic [2:0][7:0] lane_status;
    logic [2:0][63:0] lane_address;
    logic [2:0][31:0] request_tag,response_tag;
    logic [2:0][255:0] response_data;
    logic [63:0] memory_address;
    logic [31:0] requests[3],responses[3];
    logic [21:0] memory_words[3];
    assign mem_ready=&lane_command_ready;
    assign mem_done=&lane_done;
    assign mem_bytes=(memory_words[0]+memory_words[1]+memory_words[2])*22'd4;
    assign mem_status=lane_status[0]|lane_status[1]|lane_status[2];
    assign early_error=|lane_error;
    assign araddr=33'(memory_address);

    slice_read_arbiter3 #(.DEPTH(16),.TAG_WIDTH(32)) arbiter (
        .clk(memory_clk),.reset(memory_rst),.req_valid(lane_arvalid),.req_ready(lane_arready),
        .req_addr(lane_address),.req_tag(request_tag),.mem_req_valid(arvalid),.mem_req_ready(arready),
        .mem_req_addr(memory_address),.mem_rsp_valid(rvalid),.mem_rsp_ready(rready),
        .mem_rsp_data(rdata),.mem_rsp_last(rlast),.mem_rsp_error(rresp!=0),
        .rsp_valid(lane_rvalid),.rsp_error(lane_error),.rsp_ready(lane_rready),
        .rsp_data(response_data),.rsp_tag(response_tag));

    for (genvar lane = 0; lane < 3; lane++) begin : lanes
        localparam logic [21:0] EXPECT_BYTES = lane == 0 ? LANE0_BYTES : lane == 1 ? LANE1_BYTES : LANE2_BYTES;
        localparam int LO=lane==0?0:lane==1?25:49;
        localparam int HI=lane==0?25:lane==1?49:68;
        p4v2_nv12_slice_reader #(.START_BAND(LO),.END_BAND(HI),.READ_WINDOW(8)) reader (
            .clk(memory_clk),.reset(memory_rst),.cmd_valid(start_memory),.cmd_ready(lane_command_ready[lane]),
            .luma_base(mem_cmd.y),.chroma_base(mem_cmd.uv),.arvalid(lane_arvalid[lane]),.arready(lane_arready[lane]),
            .araddr(lane_address[lane]),.rvalid(lane_rvalid[lane]),.rready(lane_rready[lane]),.rlast(1'b1),
            .rresp(lane_error[lane]?2'b10:2'b00),.rdata(response_data[lane]),
            .sample_valid(produced[lane]),.sample_ready(accepted[lane]),.sample_data(pixel[lane]),.sample_last(pixel_final[lane]),
            .done_valid(lane_done[lane]),.done_ready(mem_done && mem_done_ready),.done_status(lane_status[lane]));
        assign request_tag[lane]=requests[lane];
        always_ff @(posedge memory_clk) begin
            if(memory_rst || start_memory) begin
                requests[lane]<=0;
                responses[lane]<=0;
                memory_words[lane]<=0;
            end else begin
                if(lane_arvalid[lane] && lane_arready[lane]) requests[lane]<=requests[lane]+1;
                if(lane_rvalid[lane] && lane_rready[lane]) begin
                    if(response_tag[lane]!=responses[lane]) $fatal(1,"three-lane source response tag out of order");
                    responses[lane]<=responses[lane]+1;
                end
                if(produced[lane] && accepted[lane]) memory_words[lane]<=memory_words[lane]+1;
                if(mem_done && (requests[lane]!=responses[lane] || memory_words[lane]*22'd4!=EXPECT_BYTES))
                    $fatal(1,"three-lane terminal with token debt or count mismatch");
            end
        end
        hawkeye_pr_read_buffer #(.WIDTH(33),.PARITY_STORAGE(1'b1)) stage (
            .clk(memory_clk), .reset_n(!memory_rst), .input_valid(produced[lane]), .input_ready(accepted[lane]),
            .input_payload({pixel_final[lane],pixel[lane]}), .output_valid(queued_valid[lane]),
            .output_ready(queued_ready[lane]), .output_payload(queued_data[lane]), .empty());
        p4v2_native_stream_async_fifo #(.WIDTH(33),.DEPTH(128)) pixels (
            .w_clk(memory_clk), .w_reset_n(!memory_rst), .w_valid(queued_valid[lane]), .w_ready(queued_ready[lane]),
            .w_data(queued_data[lane]), .w_credits(), .w_all_returned(),
            .r_clk(clk), .r_reset_n(!codec_rst), .r_valid(host_pixels[lane]), .r_ready(host_ready[lane]),
            .r_data(host_samples[lane]), .r_available());
        assign sample_valid[lane] = host_pixels[lane] && active && !fault && !codec_rst;
        assign sample_data[lane] = host_samples[lane][31:0];
        assign sample_last[lane] = host_samples[lane][32];
        assign host_ready[lane] = active && (fault || sample_ready[lane]);
        assign host_fire[lane] = sample_valid[lane] && sample_ready[lane];
        assign invalid_token[lane] = host_fire[lane] && (lane_closed[lane] || lane_bytes[lane] >= EXPECT_BYTES ||
                                     sample_last[lane] != (lane_bytes[lane] == EXPECT_BYTES - 22'd4));
    end

    assign {release_slot, release_tag, release_nonce} = saved_owner;
    assign release_valid = !codec_rst && active && !fault && terminal_seen && (&lane_closed) &&
                           lane_bytes[0] == LANE0_BYTES && lane_bytes[1] == LANE1_BYTES && lane_bytes[2] == LANE2_BYTES && host_pixels == 0;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            active <= 0;
            fault <= 0;
            terminal_seen <= 0;
            saved_owner <= '0;
            lane_closed <= 0;
            lane_bytes[0] <= 0;
            lane_bytes[1] <= 0;
            lane_bytes[2] <= 0;
        end else begin
            if (submit_valid && submit_ready) begin
                active <= 1;
                saved_owner <= source_cmd.owner;
                terminal_seen <= 0;
                lane_closed <= 0;
                lane_bytes[0] <= 0;
                lane_bytes[1] <= 0;
            lane_bytes[2] <= 0;
            end
            if (host_done && active && !terminal_seen) begin
                terminal_seen <= 1;
                if (terminal_from_cdc.owner != saved_owner || terminal_from_cdc.bytes != TOTAL_BYTES ||
                    terminal_from_cdc.status != 0)
                    fault <= 1;
            end
            for (int lane = 0; lane < 3; lane++) begin
                if (host_fire[lane]) begin
                    lane_bytes[lane] <= lane_bytes[lane] + 22'd4;
                    if (sample_last[lane]) lane_closed[lane] <= 1;
                end
            end
            if (|invalid_token)
                fault <= 1;
            if (release_valid && release_ready)
                active <= 0;
        end
    end
endmodule
