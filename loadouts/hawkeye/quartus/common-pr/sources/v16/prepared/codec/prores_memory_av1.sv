// Consume real pitched HD leases with the shared raster AV1 encoder. Pixel
// delivery and the checked lease-release acknowledgement are independent of
// compressed egress. The reader is DDR client ID 2, with its own AR/R lane.
module prores_memory_av1 (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic expire_valid, expire_slot,
    input logic [31:0] expire_lease,
    output logic [1:0] leases,
    output logic decode_started, decode_slot, scale_started, scale_slot, read_started, read_slot,
    output logic lease_released, released_slot,
    output logic observed_pixel_valid,
    output logic [15:0] observed_pixel,
    output logic byte_valid, byte_last,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic done_slot,
    output logic [31:0] done_lease,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid, rready,
    input logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    localparam logic [21:0] PIXELS=22'd3110400;
    localparam logic [7:0] BAD_ENCODER=8'he9, BAD_LEASE=8'hea;
    logic codec_rst, memory_rst, source_quiesced, source_recovery;
    logic source_done, source_ready, source_slot;
    logic [31:0] source_lease, source_pitch, lease0, lease1;
    logic [32:0] source_y, source_uv;
    logic [7:0] source_status;
    logic active, report, reader_seen, input_closed, output_closed, released, fault;
    logic [21:0] accepted_pixels, reader_bytes;
    logic [7:0] fault_status;
    logic release_now, release_match, source_offer;
    logic reader_host_active, reader_memory_active, reader_offer_ready, reader_submit, reader_submit_ready;
    logic reader_complete, reader_complete_ready, reader_return;
    logic [130:0] reader_command;
    logic [62:0] reader_result;
    logic reader_done_slot;
    logic [31:0] reader_done_lease;
    logic [21:0] reader_done_bytes;
    logic [7:0] reader_done_status;
    logic write_pixel, write_ready, write_last, read_pixel, pixel_ready, pixel_fire;
    logic [15:0] write_value, first_pair;
    logic have_first, pair_ready;
    logic packed_valid, packed_ready, complete_pair;
    logic [32:0] packed_pixels, pixel_token;
    logic encoder_ready, encoder_valid, encoder_last, encoder_error;
    logic [7:0] encoder_data;
    logic p_arvalid, p_arready, p_rready, h_arvalid, h_arready, h_rready;
    logic [32:0] p_araddr, h_araddr;
    logic [7:0] p_arlen;
    logic [6:0] p_arid;
    logic ar_locked, ar_grant, ar_priority, reader_owner, port_fault, fault_codec;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    altera_std_synchronizer_nocut #(.depth(3)) read_id_sync (
        .clk,.reset_n(!codec_rst),.din(port_fault),.dout(fault_codec));

    // Gate admission to the reader until the shared encoder accepts another
    // frame. A held scaler completion still owns its slot and metadata.
    assign source_offer = source_done && source_status == 0 && !active && !report && !fault && !fault_codec &&
                          leases[source_slot] && source_lease == (source_slot ? lease1 : lease0);
    assign source_ready = !codec_rst && !active && !report && !fault && !fault_codec &&
                          (source_status != 0 || !source_offer || (reader_host_active && reader_offer_ready));
    assign pixel_ready = active && (fault || fault_codec || encoder_ready);
    assign pixel_fire = read_pixel && pixel_ready;
    assign observed_pixel_valid = !codec_rst && pixel_fire && !fault && !fault_codec;
    assign observed_pixel = pixel_token[15:0];
    assign release_match = reader_seen && reader_bytes == PIXELS && accepted_pixels == PIXELS && input_closed;
    assign release_now = !codec_rst && active && !fault && !fault_codec && !released && release_match;
    assign lease_released = release_now;
    assign released_slot = done_slot;
    assign done_valid = !codec_rst && report;
    assign recovery_required = !codec_rst && (source_recovery || fault || fault_codec);
    assign quiesced = !codec_rst && source_quiesced && !active && !report && !recovery_required;
    assign byte_valid = !codec_rst && active && !fault && !fault_codec && encoder_valid;
    assign byte_last = byte_valid && encoder_last;
    assign byte_data = encoder_data;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            active <= 0;
            report <= 0;
            fault <= 0;
            accepted_pixels <= 0;
            reader_seen <= 0;
            input_closed <= 0;
            output_closed <= 0;
            released <= 0;
        end else begin
            if (report && done_ready) report <= 0;
            if (source_done && source_ready) begin
                done_slot <= source_slot;
                done_lease <= source_lease;
                accepted_pixels <= 0;
                reader_seen <= 0;
                input_closed <= 0;
                output_closed <= 0;
                released <= 0;
                if (source_status != 0 || !source_offer) begin
                    done_status <= source_status != 0 ? source_status : BAD_LEASE;
                    report <= 1;
                    if (source_status == 0) fault <= 1;
                end else active <= 1;
            end
            if (pixel_fire) begin
                accepted_pixels <= accepted_pixels + 22'd4;
                if (pixel_token[32]) input_closed <= 1;
                if (pixel_token[32] != (accepted_pixels == PIXELS - 22'd4) || accepted_pixels >= PIXELS) begin
                    fault <= 1;
                    fault_status <= BAD_ENCODER;
                end
            end
            if (reader_return && active && !reader_seen) begin
                reader_seen <= 1;
                reader_bytes <= reader_result[29:8];
                if (reader_result[62:30] != {done_slot,done_lease} || reader_result[7:0] != 0 ||
                    reader_result[29:8] != PIXELS) begin
                    fault <= 1;
                    fault_status <= reader_result[7:0] != 0 ? reader_result[7:0] : BAD_LEASE;
                end
            end
            if (active && encoder_error && !fault) begin
                fault <= 1;
                fault_status <= BAD_ENCODER;
            end
            if (release_now) released <= 1;
            if (byte_valid && byte_ready && byte_last) output_closed <= 1;
            if (active && !fault && released && output_closed) begin
                active <= 0;
                report <= 1;
                done_status <= 0;
            end else if (active && fault && reader_seen && accepted_pixels == {reader_bytes[21:2],2'b0}) begin
                // Only groups of four enter the FIFO. An incomplete group stays
                // quarantined with the failed HD lease until the common reset.
                active <= 0;
                report <= 1;
                done_status <= fault_status;
            end
        end
    end

    prores_memory_scale source (
        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap,.dual_packet,
        .quiesced(source_quiesced),.recovery_required(source_recovery),
        .cmd_valid,.cmd_ready,.cmd_bytes,.cmd_slot,.cmd_preloaded(1'b1),.cmd_lease,
        .preload_valid,.preload_ready,.preload_bytes,.preload_lease,
        .load_valid(1'b0),.load_ready(),.load_data(256'd0),.load_strb(32'd0),.load_last(1'b0),
        .expire_valid,.expire_slot,.expire_lease,.release_valid(release_now),.release_slot(done_slot),.release_lease(done_lease),
        .leases,.lease0,.lease1,.decode_started,.decode_slot,.scale_started,.scale_slot,
        .done_valid(source_done),.done_ready(source_ready),.done_status(source_status),.done_slot(source_slot),
        .done_lease(source_lease),.done_y(source_y),.done_uv(source_uv),.done_pitch(source_pitch),
        .awvalid,.wvalid,.bready,.awready,.wready,.bvalid,.awaddr,.awid,.wdata,.wstrb,.bresp,.bid,
        .arvalid(p_arvalid),.rready(p_rready),.arready(p_arready),.rvalid(rvalid && rid < 2),.rlast,
        .araddr(p_araddr),.arlen(p_arlen),.arid(p_arid),.rresp,.rid,.rdata
    );
    packet_cdc #(.CMD_BITS(131),.COMPLETION_BITS(63)) reader_mailbox (
        .host_clk(clk),.codec_clk(memory_clk),.flush_async(rst),.host_active(reader_host_active),.codec_active(reader_memory_active),
        .host_submit_valid(source_offer),.host_submit_ready(reader_offer_ready),
        .host_submit_data({source_slot,source_lease,source_y,source_uv,source_pitch}),
        .codec_submit_valid(reader_submit),.codec_submit_ready(reader_submit_ready),.codec_submit_data(reader_command),
        .codec_done_valid(reader_complete),.codec_done_ready(reader_complete_ready),
        .codec_done_data({reader_done_slot,reader_done_lease,reader_done_bytes,reader_done_status}),
        .host_done_valid(reader_return),.host_done_ready(active && !reader_seen),.host_done_data(reader_result)
    );
    assign read_started = !memory_rst && reader_memory_active && reader_submit && reader_submit_ready;
    assign read_slot = reader_command[130];
    prores_hd_axi_reader reader (
        .clk(memory_clk),.rst(memory_rst),.cmd_valid(reader_submit && reader_memory_active),.cmd_ready(reader_submit_ready),
        .cmd_slot(reader_command[130]),.cmd_lease(reader_command[129:98]),.cmd_y(reader_command[97:65]),
        .cmd_uv(reader_command[64:32]),.cmd_pitch(reader_command[31:0]),
        .pixel_valid(write_pixel),.pixel_last(write_last),.pixel_ready(write_ready),.pixel(write_value),
        .done_valid(reader_complete),.done_ready(reader_complete_ready),.done_slot(reader_done_slot),
        .done_lease(reader_done_lease),.done_bytes(reader_done_bytes),.done_status(reader_done_status),
        .arvalid(h_arvalid),.arready(h_arready),.araddr(h_araddr),.rvalid(rvalid && rid == 2),.rlast,.rready(h_rready),.rresp,.rdata
    );
    // Register the complete four-sample token between the line/byte mux and
    // the asynchronous FIFO's write RAM. A partially assembled group does not
    // cross on a read fault. Preserve any accepted group until FIFO credit.
    assign complete_pair = write_pixel && have_first;
    assign packed_ready = !packed_valid || pair_ready;
    assign write_ready = !have_first || packed_ready;
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            have_first <= 0;
            packed_valid <= 0;
        end else begin
            if (write_pixel && write_ready) begin
                have_first <= !have_first;
                if (!have_first) first_pair <= write_value;
            end
            if (packed_ready) begin
                packed_valid <= complete_pair;
                if (complete_pair) packed_pixels <= {write_last,write_value,first_pair};
            end
        end
    end
    native_stream_async_fifo #(.WIDTH(33),.DEPTH(128)) pixels (
        .w_clk(memory_clk),.w_reset_n(!memory_rst),.w_valid(packed_valid),.w_ready(pair_ready),
        .w_data(packed_pixels),
        .w_credits(),.w_all_returned(),.r_clk(clk),.r_reset_n(!codec_rst),.r_valid(read_pixel),.r_ready(pixel_ready),
        .r_data(pixel_token),.r_available()
    );
    av1_dc_gop1080 #(.INPUT_BYTES(4)) encoder (
        .clk,.rst(codec_rst),.pixel_valid(active && read_pixel && !fault && !fault_codec),.pixel_ready(encoder_ready),.pixel(pixel_token[31:0]),
        .byte_valid(encoder_valid),.byte_ready(byte_ready && byte_valid),.byte_data(encoder_data),.byte_last(encoder_last),.error(encoder_error),
        .recon_sb(9'd0),.recon_y(),.recon_u(),.recon_v()
    );

    // Preserve AR grants while stalled. ID 2 belongs to the reader, while
    // native source IDs 0 and 1 keep their existing per-stream ordering.
    assign reader_owner = ar_locked ? ar_grant : h_arvalid && (!p_arvalid || ar_priority);
    assign arvalid = !memory_rst && (reader_owner ? h_arvalid : p_arvalid);
    assign araddr = reader_owner ? h_araddr : p_araddr;
    assign arlen = reader_owner ? 8'd0 : p_arlen;
    assign arid = reader_owner ? 7'd2 : p_arid;
    assign h_arready = !memory_rst && reader_owner && arready;
    assign p_arready = !memory_rst && !reader_owner && arready;
    assign rready = !memory_rst && (rid == 2 ? h_rready : rid < 2 && p_rready);
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            ar_locked <= 0;
            ar_priority <= 0;
            port_fault <= 0;
        end else begin
            if (rvalid && rid > 2) port_fault <= 1;
            if (arvalid && arready) begin
                ar_priority <= !reader_owner;
                ar_locked <= 0;
            end else if (arvalid) begin
                ar_locked <= 1;
                ar_grant <= reader_owner;
            end
        end
    end
endmodule
