// Decode and scale as one operation, then lease only the committed tight HD
// slot. The existing packet reader and AXI bridge retain their CDC ownership.
module hevc_memory_uhd (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes,
    input logic cmd_slot, cmd_preloaded,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic load_valid,
    output logic load_ready,
    input logic [255:0] load_data,
    input logic [31:0] load_strb,
    input logic load_last,
    input logic expire_valid, expire_slot,
    input logic [31:0] expire_lease,
    input logic release_valid, release_slot,
    input logic [31:0] release_lease,
    output logic [1:0] leases,
    output logic [31:0] lease0, lease1,
    output logic decode_started, decode_slot, scale_started, scale_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic done_slot,
    output logic [31:0] done_lease,
    output logic [32:0] done_y, done_uv,
    output logic [31:0] done_pitch,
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

    localparam logic [32:0] SCRATCH = 33'h102000000;
    localparam logic [32:0] RAW_REFERENCE0 = 33'h100000000;
    // Virtual contiguous reference banks translated below the staged AXI port.
    localparam logic [32:0] REFERENCE0 = 33'h103000000;
    localparam logic [32:0] REFERENCE1 = 33'h104000000;
    localparam logic [7:0] BAD_AU = 8'he1, EXPIRED = 8'he3;
    typedef enum logic [1:0] {IDLE, DECODE, REPORT, HOLD} state_t;
    state_t state;
    logic core_ready, core_idle, core_done, core_committed, core_ref_valid, core_recovery;
    logic valid_descriptor, admitted, expired, owns_lease;
    logic codec_rst;
    logic [7:0] core_status;
    bank2b_axi::request_t request;
    bank2b_axi::response_t response;

    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) rst_codec (
        .clk, .reset_in(rst), .reset_out(codec_rst)
    );

    function automatic logic [32:0] local_address(input logic [32:0] address);
        return address >= SCRATCH ? address : REFERENCE0 + (address - RAW_REFERENCE0);
    endfunction

    assign valid_descriptor = cmd_preloaded && preload_valid && dual_packet &&
                              cmd_bytes != 0 && cmd_bytes <= 24'd65536 &&
                              preload_bytes == cmd_bytes && preload_lease == cmd_lease;
    assign cmd_ready = !codec_rst && !quiesce && !recovery_required && state == IDLE && core_ready;
    assign admitted = cmd_ready && cmd_valid;
    assign preload_ready = admitted && valid_descriptor;
    assign decode_started = preload_ready;
    assign decode_slot = cmd_slot;
    assign scale_started = 0;
    assign scale_slot = 0;
    assign load_ready = 0;
    assign recovery_required = !codec_rst && core_recovery;
    assign quiesced = !codec_rst && state == IDLE && core_idle && !recovery_required;
    assign done_valid = !codec_rst && state == REPORT;
    assign done_pitch = 3840;
    assign done_uv = done_y + 33'd8294400;
    assign lease0 = done_lease;
    assign lease1 = done_lease;
    assign leases = owns_lease ? (done_slot ? 2'b10 : 2'b01) : 2'b00;

    assign araddr = local_address(request.ar.addr);
    assign awaddr = local_address(request.aw.addr);
    assign {awvalid, awid, arvalid, arid, arlen} = {request.aw.valid, request.aw.id, request.ar.valid,
                                                   request.ar.id, request.ar.len};
    assign {wvalid, wdata, wstrb, rready, bready} = {request.wvalid, request.wdata, request.wstrb,
                                                   request.rready, request.bready};
    assign response = {arready, awready, wready, rvalid, rlast, bvalid, rresp, bresp, rid, bid, rdata};

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            state <= IDLE;
            owns_lease <= 0;
            expired <= 0;
        end else begin
            if (expire_valid && expire_slot == done_slot && expire_lease == done_lease && state == DECODE)
                expired <= 1;
            case (state)
                IDLE: if (admitted) begin
                    done_lease <= cmd_lease;
                    done_slot <= cmd_slot;
                    expired <= 0;
                    if (valid_descriptor)
                        state <= DECODE;
                    else begin
                        done_status <= BAD_AU;
                        state <= REPORT;
                    end
                end
                DECODE: if (core_done) begin
                    done_y <= core_committed ? REFERENCE1 : REFERENCE0;
                    done_status <= expired ? EXPIRED : core_status;
                    owns_lease <= !expired && core_status == 0 && core_ref_valid;
                    state <= REPORT;
                end
                REPORT: if (done_ready)
                    state <= owns_lease ? HOLD : IDLE;
                HOLD: if (release_valid && release_slot == done_slot && release_lease == done_lease) begin
                    owns_lease <= 0;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end

    codec_ddr_packet_dualclock_owner_with_diag core (
        .clk, .memory_clk, .rst, .flush(1'b0), .memory_ready,
        .command_valid(preload_ready), .command_ready(core_ready),
        .input_offset(cmd_slot ? 24'h400000 : 24'd0), .output_offset(24'hb40000), .input_bytes(cmd_bytes[16:0]),
        .done_valid(core_done), .done_ready(state == DECODE), .done_status(core_status), .output_bytes(),
        .borrow_memory(), .memory_granted(), .scratch_owner(), .codec_flush(), .codec_quiet(), .scratch_quiet(),
        .reference_valid(core_ref_valid), .backend_quiesce(1'b0), .backend_idle(core_idle), .backend_quiesced(),
        .committed_bank(core_committed), .recovery_required(core_recovery),
        .decoded_fire(), .observed_ref_fire(), .observed_ref_wait(), .observed_write_wait(),
        .decoded_pixels(), .observed_ref_sample(), .writes_accepted(), .reads_returned(), .writes_retired(), .commits(),
        .pio_flush(1'b0), .pio_s_valid(1'b0), .pio_s_last(1'b0), .pio_s_data(8'd0), .pio_s_ready(),
        .pio_byte_valid(), .pio_byte_last(), .pio_byte_data(), .pio_byte_ready(1'b0),
        .pio_done_valid(), .pio_done_status(), .pio_done_ready(1'b0), .stage_backend_idle(),
        .memory_request(request), .memory_response(response)
    );
endmodule
