module hevc_av1_duplex_persona_lane #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input  logic clk,
    input  logic memory_clk,
    input  logic reset,
    input  logic memory_ready,
    input  logic quiesce,
    output logic quiesced,
    output logic recovery_required,

    input  hawkeye_frame_pkg::frame_command_t command,
    input  logic command_valid,
    output logic command_ready,
    input  logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input  logic release_valid,
    input  hawkeye_frame_pkg::frame_tag_t release_tag,

    output logic awvalid,
    input  logic awready,
    output logic [63:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic bvalid,
    output logic bready,
    input  logic [1:0] bresp,
    input  logic [6:0] bid,
    output logic arvalid,
    input  logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input  logic rvalid,
    output logic rready,
    input  logic rlast,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata
);
    localparam logic [23:0] OUTPUT_OFFSET = 24'hb40000;
    localparam logic [63:0] OUTPUT_ADDRESS = DDR_BASE + {40'd0, OUTPUT_OFFSET};
    localparam logic [63:0] DONOR_REFERENCE_BASE = 64'h100000000;
    localparam logic [63:0] DONOR_SCRATCH_BASE = 64'h102000000;
    localparam logic [63:0] REFERENCE_BASE = DDR_BASE + 64'h01000000;

    logic active_slot;
    wire [23:0] packet_offset = active_slot ? 24'h400000 : 24'd0;
    always_ff @(posedge clk) begin
        if (reset)
            active_slot <= 1'b0;
        else if (command_valid && command_ready)
            active_slot <= command.tag.sequence_id[0];
    end
    logic core_reset, core_valid, core_done_ready;
    logic [23:0] core_input_bytes;
    logic core_ready, core_quiesced, core_done;
    logic [7:0] core_status;
    logic [16:0] core_bytes;
    bank2b_axi::request_t request;
    bank2b_axi::response_t response;

    function automatic logic [63:0] translate_address(input logic [32:0] address);
        logic [63:0] extended_address;
        logic [8:0] source_page;
        logic [7:0] translated_page;
        logic negative_page;
        if (DDR_BASE == 0) begin
            // The two source apertures and both target bases are 16 MiB aligned.
            // Below the scratch boundary, the reference offset is -255 pages.
            // Retain the original 64-bit wrap for out-of-aperture addresses.
            source_page = address[32:24];
            translated_page = source_page >= 9'd258 ? source_page[7:0] - 8'd2 :
                                                       source_page[7:0] + 8'd1;
            negative_page = source_page < 9'd255;
            return {{32{negative_page}}, translated_page, address[23:0]};
        end
        extended_address = {31'd0, address};
        return extended_address >= DONOR_SCRATCH_BASE ? DDR_BASE + extended_address - DONOR_SCRATCH_BASE :
                                                        REFERENCE_BASE + extended_address - DONOR_REFERENCE_BASE;
    endfunction

    assign awaddr = translate_address(request.aw.addr);
    assign araddr = translate_address(request.ar.addr);
    assign {awvalid, awid, arvalid, arid, arlen} = {request.aw.valid, request.aw.id,
                                                   request.ar.valid, request.ar.id, request.ar.len};
    assign {wvalid, wdata, wstrb, rready, bready} = {request.wvalid, request.wdata, request.wstrb,
                                                   request.rready, request.bready};
    assign response = {arready, awready, wready, rvalid, rlast, bvalid, rresp, bresp, rid, bid, rdata};

    hevc_av1_duplex_control #(.INPUT_ADDRESS(DDR_BASE), .OUTPUT_ADDRESS(OUTPUT_ADDRESS),
                         .MAX_INPUT_BYTES(24'd65536)) control (.core_lease(), .core_release(), .*);

    // This externally staged core processes one AU at a time. Scratch holds
    // input and AV1 bytes, and the two separate reference slots remain private.
    codec_ddr_packet_dualclock_owner_with_diag core (
        .clk, .memory_clk, .rst(core_reset), .flush(1'b0), .memory_ready,
        .command_valid(core_valid), .command_ready(core_ready),
        .input_offset(packet_offset), .output_offset(OUTPUT_OFFSET + packet_offset), .input_bytes(core_input_bytes[16:0]),
        .done_valid(core_done), .done_ready(core_done_ready), .done_status(core_status), .output_bytes(core_bytes),
        .borrow_memory(), .memory_granted(), .scratch_owner(), .codec_flush(), .codec_quiet(), .scratch_quiet(),
        .reference_valid(), .backend_quiesce(1'b0), .backend_idle(core_quiesced), .backend_quiesced(),
        .committed_bank(), .recovery_required, .decoded_fire(), .observed_ref_fire(), .observed_ref_wait(),
        .observed_write_wait(), .decoded_pixels(), .observed_ref_sample(), .writes_accepted(), .reads_returned(),
        .writes_retired(), .commits(), .pio_flush(1'b0), .pio_s_valid(1'b0), .pio_s_last(1'b0), .pio_s_data(8'd0),
        .pio_s_ready(), .pio_byte_valid(), .pio_byte_last(), .pio_byte_data(), .pio_byte_ready(1'b0),
        .pio_done_valid(), .pio_done_status(), .pio_done_ready(1'b0), .stage_backend_idle(),
        .memory_request(request), .memory_response(response)
    );
endmodule
