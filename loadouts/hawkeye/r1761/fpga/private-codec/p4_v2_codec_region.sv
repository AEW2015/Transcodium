// Explicit slot codec lane for the private P4 v2 board branch.
module p4_v2_codec_region import p4_three_slot_lease_pkg::*; import hawkeye_mem_pkg::*; #(
    parameter logic [63:0] BANK_OFFSET = 64'd0
) (
    input logic clk, memory_clk, memory_reset_n, memory_admit, rst, quiesce,
    input logic [31:0] persona_epoch, stream_epoch,
    input logic submit,
    input owner_t submit_owner,
    input logic [31:0] codec_length,
    output logic submit_ready,
    output logic fence_valid, fence_ok,
    output owner_t fence_owner,
    output logic [31:0] fence_bytes,
    input logic fence_ready,
    input logic release_valid,
    input owner_t release_owner,
    output logic release_accepted,
    output logic [2:0] output_leases,
    output logic quiesced, fault, memory_fault,
    output mem_request_t scratch_req, input mem_response_t scratch_rsp,
    output mem_request_t codec_base_request,
    input mem_response_t codec_base_response
);
    import hawkeye_frame_pkg::*;
    localparam logic [32:0] DONOR_BASE=33'h102000000;
    // Fold the lane offset and donor subtraction into one constant before
    // the local arbitration and board command queues.
    localparam logic [63:0] BANK_TRANSLATION = 64'(DONOR_BASE) - BANK_OFFSET;
    logic decode_busy;
    logic packet_quiesced;
    owner_t encoder_owner;
    logic [31:0] encoder_nonce;
    logic writer_result,writer_result_ready;
    logic encoder_fault,packed_done;
    logic [1:0] writer_result_slot;
    frame_tag_t writer_result_tag;
    logic [31:0] writer_result_nonce;
    logic [7:0] writer_status;
    logic [22:0] writer_bytes;
    logic [32:0] writer_result_base;
    function automatic logic [31:0] nonce(input owner_t owner);
        return owner.tag.sequence_id + 32'd31;
    endfunction
    function automatic logic [32:0] output_base(input logic [1:0] slot);
        case (slot)
            2'd0: return DONOR_BASE+33'h01000000;
            2'd1: return DONOR_BASE+33'h01500000;
            2'd2: return DONOR_BASE+33'h01a00000;
            default: return 0;
        endcase
    endfunction
    logic dec_ready,dec_rejected,dec_start,dec_done,dec_done_ready;
    logic dec_recovery,dec_release_accept;
    logic [1:0] dec_start_slot,dec_done_slot;
    logic [7:0] dec_status;
    frame_tag_t dec_done_tag;
    logic [31:0] dec_done_nonce,dec_pitch;
    logic [32:0] dec_y,dec_uv;
    typedef struct packed {
        logic [7:0] status;
        logic [1:0] slot;
        frame_tag_t tag;
        logic [32:0] y,uv;
        logic [31:0] pitch;
    } decode_completion_t;
    decode_completion_t completion;
    // Stop a small slot table from absorbing the launch-side snapshot.
    (* preserve, dont_retime *) logic [31:0] completion_nonce;
    logic completion_valid,completion_pending,completion_has_scratch,completion_error;
    logic [2:0] scratch_leases;
    logic da,da_ready,d_rv,d_rr,d_rl,d_aw,d_awr,d_w,d_wr,d_b,d_br;
    logic [32:0] da_addr,d_awaddr;
    logic [7:0] da_len;
    logic [6:0] da_id,d_awid;
    logic [255:0] d_rdata,d_wdata;
    logic [31:0] d_strb;
    logic ra,ra_ready,r_rv,r_rr,r_rl;
    logic [32:0] ra_addr;
    logic [255:0] r_rdata;
    logic e_aw,e_awr,e_w,e_wr,e_b,e_br;
    logic [32:0] e_awaddr;
    logic [6:0] e_awid;
    logic [255:0] e_wdata;
    logic [31:0] e_strb;

    logic reader_ready,reader_fault,reader_active,scratch_return;
    logic [1:0] scratch_slot;
    frame_tag_t scratch_tag;
    logic [31:0] scratch_nonce;
    logic [2:0] sample_valid,sample_ready,sample_last;
    logic [2:0][31:0] sample_data;
    logic encoder_ready,encoder_reset,launch_frame,encoder_start,encoder_busy,writer_ready;
    logic byte_valid,byte_ready,byte_last,seen_last,scratch_done,terminal_sent,terminal_ready;
    logic [31:0] byte_data;
    logic [2:0] byte_count;

    prores_memory_scale_explicit #(.WORKERS(5)) decoder (
        .clk,.memory_clk,.rst,.memory_ready(memory_admit),.quiesce,.allow_overlap(1'b1),.dual_packet(1'b1),
        .quiesced(packet_quiesced),.recovery_required(dec_recovery),.cmd_valid(submit),.cmd_ready(dec_ready),
        .cmd_bytes(codec_length[23:0]),.cmd_slot(submit_owner.slot),.cmd_preloaded(1'b1),
        .active_persona_epoch(persona_epoch),.active_stream_epoch(stream_epoch),.cmd_tag(submit_owner.tag),.cmd_rejected(dec_rejected),
        .cmd_lease(nonce(submit_owner)),.preload_valid(1'b1),.preload_ready(),.preload_bytes(codec_length[23:0]),
        .preload_lease(nonce(submit_owner)),.preload_slot(submit_owner.slot),.preload_tag(submit_owner.tag),
        .load_valid(1'b0),.load_ready(),.load_data('0),.load_strb('0),.load_last(1'b0),
        .expire_valid(1'b0),.expire_slot('0),.expire_lease('0),.expire_tag('0),.expire_accepted(),
        .release_valid(scratch_return),.release_slot(scratch_slot),.release_lease(scratch_nonce),.release_tag(scratch_tag),
        .release_accepted(dec_release_accept),.leases(scratch_leases),.lease0(),.lease1(),.lease2(),
        .decode_started(dec_start),.decode_slot(dec_start_slot),.scale_started(),.scale_slot(),
        .done_valid(dec_done),.done_ready(dec_done_ready),.done_status(dec_status),.done_slot(dec_done_slot),
        .done_tag(dec_done_tag),.done_lease(dec_done_nonce),.done_y(dec_y),.done_uv(dec_uv),.done_pitch(dec_pitch),
        .awvalid(d_aw),.wvalid(d_w),.bready(d_br),.awready(d_awr),.wready(d_wr),.bvalid(d_b),
        .awaddr(d_awaddr),.awid(d_awid),.wdata(d_wdata),.wstrb(d_strb),.bresp(scratch_rsp.bresp),.bid(scratch_rsp.bid),
        .arvalid(da),.rready(d_rr),.arready(da_ready),.rvalid(d_rv),.rlast(d_rl),.araddr(da_addr),.arlen(da_len),
        .arid(da_id),.rresp(codec_decode_response.rresp),.rid(codec_decode_response.rid),.rdata(d_rdata));

    // Snapshot the oldest completion before driving launch and fence logic.
    // Keep the decoder's pending owner until all launch sinks, or the error fence, accept it.
    always_ff @(posedge clk) begin
        if (rst) completion_valid<=0;
        else if (dec_done_ready) completion_valid<=0;
        else if (!completion_valid && dec_done) begin
            completion_valid<=1;
            completion_nonce<=dec_done_nonce;
            completion<='{status:dec_status,slot:dec_done_slot,tag:dec_done_tag,
                          y:dec_y,uv:dec_uv,pitch:dec_pitch};
        end
    end
    assign completion_pending=!rst && completion_valid;
    assign completion_has_scratch=completion_pending && scratch_leases[completion.slot];
    assign completion_error=completion_pending && completion.status!=0;
    // Keep descriptor validation and the two owner reservations on the
    // codec side of the launch token. Encoder FIFO control consumes only
    // the registered token and the encoder's own readiness.
    assign launch_frame=completion_pending && completion.status==0 && !encoder_busy &&
                        encoder_ready && reader_ready && writer_ready;
    assign dec_done_ready=launch_frame || (completion_error && fence_ready && !writer_result);

    p4_v2_encoder_launch launch (
        .clk,.rst,.reserve(launch_frame),.start_valid(encoder_start),.start_ready(encoder_ready));

    p4_explicit_three_slice_reader reader (
        .clk,.memory_clk,.rst,.submit_valid(launch_frame),.submit_ready(reader_ready),.submit_rejected(),
        .submit_slot(completion.slot),.owner_slot(completion.slot),.submit_tag(completion.tag),.owner_tag(completion.tag),
        .submit_nonce(completion_nonce),.owner_nonce(completion_nonce),.owner_valid(completion_has_scratch),
        .submit_y(completion.y),.submit_uv(completion.uv),.submit_pitch(completion.pitch),.active(reader_active),.fault(reader_fault),
        .release_valid(scratch_return),.release_ready(dec_release_accept),.release_slot(scratch_slot),
        .release_tag(scratch_tag),.release_nonce(scratch_nonce),.sample_valid,.sample_ready,.sample_data,.sample_last,
        .arvalid(ra),.arready(ra_ready),.araddr(ra_addr),.rvalid(r_rv),.rlast(r_rl),.rready(r_rr),.rresp(codec_reader_response.rresp),.rdata(r_rdata));

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) reset_enc(.clk,.reset_in(rst),.reset_out(encoder_reset));
    packed_three_slice_encoder #(
        .HEADER0("codec-rtl/p4-v2-header0.hex"),.HEADER1("codec-rtl/p4-v2-header1.hex"),.HEADER2("codec-rtl/p4-v2-header2.hex")) encoder (
        .clk,.rst(encoder_reset),.start_valid(encoder_start),.start_ready(encoder_ready),.abort(1'b0),
        .sample_valid,.sample_ready,.sample_data,.word_valid(byte_valid),.word_ready(byte_ready),
        .word_data(byte_data),.word_count(byte_count),.word_last(byte_last),.picture_done(packed_done),
        .active(),.fault(encoder_fault));
    p4_explicit_encoded_output writer (
        .clk,.memory_clk,.rst,.offer_valid(launch_frame),.offer_ready(writer_ready),.offer_rejected(),
        .offer_slot(completion.slot),.owner_slot(completion.slot),.offer_tag(completion.tag),.owner_tag(completion.tag),
        .offer_nonce(completion_nonce),.owner_nonce(completion_nonce),.offer_output_donor(output_base(completion.slot)),
        .owner_valid(completion_has_scratch),
        .source_slot(encoder_owner.slot),.source_tag(encoder_owner.tag),.source_nonce(encoder_nonce),
        .byte_valid(byte_valid),.byte_last,.byte_ready(byte_ready),.source_rejected(),.byte_data,.byte_count,
        .source_terminal_valid(seen_last && scratch_done && !terminal_sent),.source_terminal_ready(terminal_ready),.source_status(8'd0),
        .result_valid(writer_result),.result_ready(writer_result_ready),.result_slot(writer_result_slot),
        .result_tag(writer_result_tag),.result_nonce(writer_result_nonce),.result_status(writer_status),
        .result_bytes(writer_bytes),.result_output_donor(writer_result_base),.leased(output_leases),
        .release_valid,.release_fenced(1'b1),.release_slot(release_owner.slot),.release_tag(release_owner.tag),
        .release_nonce(nonce(release_owner)),.release_accepted,
        .awvalid(e_aw),.wvalid(e_w),.bready(e_br),.awready(e_awr),.wready(e_wr),.bvalid(e_b),
        .awaddr(e_awaddr),.awid(e_awid),.wdata(e_wdata),.wstrb(e_strb),.bresp(codec_writer_response.bresp),.bid(codec_writer_response.bid));

    mem_request_t codec_decode_request,codec_writer_request;
    mem_response_t codec_decode_response,codec_reader_response,codec_writer_response;
    logic codec_bank_idle,codec_base_empty,codec_write_pipe_empty;
    mem_request_t codec_mux_request;
    mem_response_t codec_mux_response;
    localparam logic [6:0] PAIRED_READER_ID=7'd5;
    hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(16)) codec_mux (
        .clk(memory_clk),.reset_n(memory_reset_n),.admit(memory_admit),.base_request(codec_decode_request),.base_response(codec_decode_response),
        .upload_request(codec_writer_request),.upload_response(codec_writer_response),
        .download_request('0),.download_response(),
        .memory_request(codec_mux_request),.memory_response(codec_mux_response),
        .idle(codec_bank_idle),.protocol_fault(memory_fault),.base_read_empty(codec_base_empty));

    p4_v2_write_command_pipeline #(.PIPE_READ_ADDRESS(1'b1), .AR_OCCUPANCY_FLAGS(1'b1)) codec_write_pipe (
        .clk(memory_clk), .reset_n(memory_reset_n), .input_request(codec_mux_request), .input_response(codec_mux_response),
        .output_request(codec_base_request), .output_response(codec_base_response), .empty(codec_write_pipe_empty));

    always_comb begin
        codec_decode_request='0;
        codec_decode_request.arvalid=da;
        codec_decode_request.araddr=64'(da_addr) - BANK_TRANSLATION;
        codec_decode_request.arlen=da_len;
        codec_decode_request.arid=da_id;
        codec_decode_request.rready=d_rr;
        scratch_req='0;
        scratch_req.awvalid=d_aw;
        scratch_req.awaddr=64'(d_awaddr) - BANK_TRANSLATION;
        scratch_req.awid=d_awid;
        scratch_req.wvalid=d_w;
        scratch_req.wdata=d_wdata;
        scratch_req.wstrb=d_strb;
        scratch_req.bready=d_br;

        scratch_req.arvalid=ra;
        scratch_req.araddr=64'(ra_addr) - BANK_TRANSLATION;
        scratch_req.arid=PAIRED_READER_ID;
        scratch_req.rready=r_rr;
        codec_writer_request='0;
        codec_writer_request.awvalid=e_aw;
        codec_writer_request.awaddr=64'(e_awaddr) - BANK_TRANSLATION;
        codec_writer_request.awid=e_awid;
        codec_writer_request.wvalid=e_w;
        codec_writer_request.wdata=e_wdata;
        codec_writer_request.wstrb=e_strb;
        codec_writer_request.bready=e_br;
    end

    assign codec_reader_response=scratch_rsp;
    assign da_ready=codec_decode_response.arready;
    assign {d_rv,d_rl,d_rdata}={codec_decode_response.rvalid,codec_decode_response.rlast,codec_decode_response.rdata};
    assign {d_awr,d_wr,d_b}={scratch_rsp.awready,scratch_rsp.wready,scratch_rsp.bvalid};
    assign ra_ready=codec_reader_response.arready;
    assign {r_rv,r_rl,r_rdata}={codec_reader_response.rvalid,codec_reader_response.rlast,codec_reader_response.rdata};
    assign {e_awr,e_wr,e_b}={codec_writer_response.awready,codec_writer_response.wready,codec_writer_response.bvalid};
    assign submit_ready=dec_ready && !decode_busy && !quiesce &&
                        submit_owner.tag.sequence_id<=32'hffffffe0;
    assign fence_valid=writer_result || completion_error;
    assign fence_ok=writer_result && writer_status==0;
    assign fence_owner=writer_result ? owner_t'({writer_result_slot,writer_result_tag}) :
                                       owner_t'({completion.slot,completion.tag});
    assign fence_bytes=writer_result ? {9'd0,writer_bytes} : 0;
    assign writer_result_ready=fence_ready;
    assign quiesced=packet_quiesced && !decode_busy && !completion_pending && !encoder_busy &&
                    !reader_active && output_leases==0 && codec_bank_idle && codec_write_pipe_empty;
    assign fault=dec_recovery || dec_rejected || reader_fault || encoder_fault;
    always_ff @(posedge clk) begin
        if (rst) begin
            decode_busy<=0;
            encoder_busy<=0;
            encoder_owner<='0;
            encoder_nonce<=0;
            seen_last<=0;
            scratch_done<=0;
            terminal_sent<=0;
        end else begin
            if (submit) decode_busy<=1;
            if (dec_done_ready) decode_busy<=0;
            if (launch_frame) begin
                encoder_busy<=1;
                encoder_owner<=owner_t'({completion.slot,completion.tag});
                encoder_nonce<=completion_nonce;
                seen_last<=0;
                scratch_done<=0;
                terminal_sent<=0;
            end
            if (byte_valid && byte_ready && byte_last) seen_last<=1;
            if (scratch_return && dec_release_accept) scratch_done<=1;
            if (seen_last && scratch_done && !terminal_sent && terminal_ready) terminal_sent<=1;
            if (writer_result && writer_result_ready) encoder_busy<=0;
        end
    end
endmodule

// Reader and writer have already accepted the same frame before this valid
// becomes visible. A stall holds the token; reset abandons it with the sinks.
module p4_v2_encoder_launch (
    input logic clk, rst,
    input logic reserve,
    output logic start_valid,
    input logic start_ready
);
    logic pending;

    assign start_valid = pending && !rst;

    always_ff @(posedge clk) begin
        if (rst) pending <= 1'b0;
        else if (reserve) pending <= 1'b1;
        else if (start_valid && start_ready) pending <= 1'b0;
    end
endmodule

// Preserve independent AXI AW and W handshakes. Each queue keeps its order,
// and the codec arbiter retains the write-owner ledger until downstream B.
module p4_v2_write_command_pipeline import hawkeye_mem_pkg::*; #(
    parameter bit PIPE_READ_ADDRESS = 1'b0,
    parameter bit AR_OCCUPANCY_FLAGS = 1'b0
) (
    input logic clk, reset_n,
    input mem_request_t input_request,
    output mem_response_t input_response,
    output mem_request_t output_request,
    input mem_response_t output_response,
    output logic empty
);
    logic aw_empty, w_empty, aw_valid, w_valid, aw_space, w_space;
    logic ar_empty, ar_valid, ar_space;
    logic [63:0] ar_address;
    logic [7:0] ar_length;
    logic [6:0] ar_id;
    logic [63:0] address;
    logic [6:0] id;
    logic [255:0] data;
    logic [31:0] strb;

    hawkeye_pr_read_buffer #(.WIDTH(71), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) aw_pipe (
        .clk, .reset_n,
        .input_valid(input_request.awvalid), .input_ready(aw_space),
        .input_payload({input_request.awaddr, input_request.awid}),
        .output_valid(aw_valid), .output_ready(output_response.awready),
        .output_payload({address,id}), .empty(aw_empty));
    hawkeye_pr_read_buffer #(.WIDTH(288), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) w_pipe (
        .clk, .reset_n,
        .input_valid(input_request.wvalid), .input_ready(w_space),
        .input_payload({input_request.wdata, input_request.wstrb}),
        .output_valid(w_valid), .output_ready(output_response.wready),
        .output_payload({data,strb}), .empty(w_empty));

    if (PIPE_READ_ADDRESS) begin : buffer_read_address
        hawkeye_pr_read_buffer #(
            .WIDTH(79), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1),
            .INDEPENDENT_OCCUPANCY_FLAGS(AR_OCCUPANCY_FLAGS)
        ) ar_pipe (
            .clk, .reset_n,
            .input_valid(input_request.arvalid), .input_ready(ar_space),
            .input_payload({input_request.araddr, input_request.arlen, input_request.arid}),
            .output_valid(ar_valid), .output_ready(output_response.arready),
            .output_payload({ar_address, ar_length, ar_id}), .empty(ar_empty));
    end else begin : pass_read_address
        assign ar_space = output_response.arready;
        assign ar_valid = input_request.arvalid;
        assign ar_address = input_request.araddr;
        assign ar_length = input_request.arlen;
        assign ar_id = input_request.arid;
        assign ar_empty = 1'b1;
    end

    assign empty = aw_empty && w_empty && ar_empty;
    always_comb begin
        output_request = input_request;
        output_request.awvalid = aw_valid;
        output_request.awaddr = address;
        output_request.awid = id;
        output_request.wvalid = w_valid;
        output_request.wdata = data;
        output_request.wstrb = strb;
        output_request.arvalid = ar_valid;
        output_request.araddr = ar_address;
        output_request.arlen = ar_length;
        output_request.arid = ar_id;
        input_response = output_response;
        input_response.awready = aw_space;
        input_response.wready = w_space;
        input_response.arready = ar_space;
    end
endmodule
