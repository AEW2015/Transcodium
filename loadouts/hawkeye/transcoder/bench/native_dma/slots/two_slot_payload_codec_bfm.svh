    import hawkeye_frame_pkg::*;
    typedef enum logic [2:0] {IDLE, READ, WAIT_R, WRITE, WAIT_B, REPORT} state_t;
    state_t state = IDLE;
    frame_command_t offered, saved;
    persona_result_t memory_result, codec_result;
    logic offered_valid, result_valid, result_ready;
    logic codec_valid, codec_ready, force_keyframe;
    logic aw_sent, w_sent;

    frame_gate_two_slots #(.INPUT_BASE(DDR_BASE), .OUTPUT_BASE(DDR_BASE + 64'h00b40000)) gate (
        .clk, .reset_n(!reset), .admission_open(memory_ready && !quiesce),
        .persona_epoch, .persona_random_access_required(1'b1), .random_access_completed(),
        .stream_reset_valid, .stream_reset_ready, .stream_reset_done, .stream_epoch,
        .stream_backend_idle(state == IDLE), .stream_idle(quiesced), .slot_free,
        .command, .command_valid, .command_ready, .persona_command(offered),
        .persona_command_valid(codec_valid), .persona_command_ready(codec_ready), .force_keyframe,
        .persona_result(codec_result), .persona_result_valid(result_valid),
        .fence_tag(codec_result.tag), .fence_valid(result_valid),
        .completion, .completion_valid, .completion_ready(completion_pop),
        .host_release_tag, .host_release_valid, .persona_release_tag(), .persona_release_valid(host_release_accepted)
    );

    wire frame_command_t memory_command;
    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(frame_command_t)), .RESPONSE_WIDTH($bits(persona_result_t))) command_link (
        .source_clk(clk), .target_clk(memory_clk), .reset_n(!reset),
        .source_request_valid(codec_valid), .source_request_ready(codec_ready), .source_request(offered),
        .source_response_valid(result_valid), .source_response_ready(1'b1), .source_response(codec_result),
        .target_request_valid(offered_valid), .target_request_ready(state == IDLE), .target_request(memory_command),
        .target_response_valid(state == REPORT), .target_response_ready(result_ready), .target_response(memory_result)
    );

    assign descriptor_issued = codec_valid && codec_ready;
    assign codec_result_valid = result_valid;
    assign {host_access_allowed, host_lease_valid, recovery_required} = '0;
    assign arvalid = state == READ;
    assign araddr = saved.input_address;
    assign arlen = 0;
    assign arid = 7'd42;
    assign rready = state == WAIT_R;
    assign awvalid = state == WRITE && !aw_sent;
    assign awaddr = saved.output_address;
    assign awid = 7'd43;
    assign wvalid = state == WRITE && !w_sent;
    assign wstrb = 32'h0000_1fff;
    assign bready = state == WAIT_B;

    always_ff @(posedge memory_clk) begin
        if (reset) begin
            state <= IDLE;
            saved <= '0;
            memory_result <= '0;
            aw_sent <= 0;
            w_sent <= 0;
            wdata <= '0;
        end else begin
            case (state)
                IDLE: if (offered_valid) begin
                    saved <= memory_command;
                    state <= READ;
                end
                READ: if (arready) state <= WAIT_R;
                WAIT_R: if (rvalid) begin
                    if (rid != arid || rresp || !rlast) $fatal(1, "codec input response mismatch");
                    wdata <= {152'd0, rdata[103:0]};
                    aw_sent <= 0;
                    w_sent <= 0;
                    state <= WRITE;
                end
                WRITE: begin
                    if (awready) aw_sent <= 1;
                    if (wready) w_sent <= 1;
                    if ((aw_sent || awready) && (w_sent || wready)) state <= WAIT_B;
                end
                WAIT_B: if (bvalid) begin
                    if (bid != awid || bresp) $fatal(1, "codec output fence mismatch");
                    memory_result <= {saved.tag, 32'd13, FRAME_OK, 1'b1};
                    state <= REPORT;
                end
                REPORT: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule

module two_slot_payload_emif_bfm (
    input logic clk, reset,
    input logic read_request, write_request,
    input logic [24:0] address,
    input logic [255:0] write_data,
    input logic [31:0] byte_enable,
    output logic ready, read_valid,
    output logic [255:0] read_data
);
    logic [255:0] words [4];
    logic [255:0] return_data [6];
    logic [5:0] read_pipe = 0;
    int cycles = 0;

    function automatic int index(input logic [24:0] word_address);
        case (word_address)
            25'h00000: return 0;
            25'h20000: return 1;
            25'h5a000: return 2;
            25'h7a000: return 3;
            default: return -1;
        endcase
    endfunction

    assign ready = (cycles % 5) != 0;
    assign read_valid = read_pipe[5];
    assign read_data = return_data[5];

    always @(posedge clk) begin
        if (reset) begin
            for (int entry = 0; entry < 4; entry++) words[entry] <= {32{8'ha5}};
            read_pipe <= 0;
        end else begin
            cycles <= cycles + 1;
            read_pipe <= {read_pipe[4:0], read_request && ready};
            for (int stage = 1; stage < 6; stage++)
                return_data[stage] <= return_data[stage-1];
            if ((read_request || write_request) && ready && index(address) < 0)
                $fatal(1, "native memory address escaped the two modeled slots: %h", address);
            if (read_request && ready) return_data[0] <= words[index(address)];
            if (write_request && ready)
                for (int byte_index = 0; byte_index < 32; byte_index++)
                    if (byte_enable[byte_index])
                        words[index(address)][byte_index*8 +: 8] <= write_data[byte_index*8 +: 8];
        end
    end
endmodule
