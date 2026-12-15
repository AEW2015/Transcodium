    // Specialization for paired-fast. Keep both Linux queue entries, but
    // dispatch only one command at a time. The BAR checks the two address
    // spans, alignment, credit, epoch, staged words and completion identity.
    localparam logic [31:0] CAM3_REQUEST = 32'h336d6163;
    localparam logic [7:0] READ_TAG = 8'h00, FENCE_TAG = 8'h1f;
    localparam int MAX_BYTES = CAPACITY_BEATS * 32;
    localparam int CW = $clog2(MAX_BYTES + 1);

    // Keep the split shell's unused LPDDR port and cam5 ports inactive.
    assign {arvalid,araddr,arlen,rready,awvalid,awaddr,awlen,wvalid,wdata,wstrb,wlast,bready} = '0;
    assign {arsize,awsize,arburst,awburst} = {3'd5,3'd5,2'b01,2'b01};
    assign {raw_desc_ready,raw_release_valid,raw_release_slot,raw_release_good,raw_release_frame_id,
            raw_cmd_valid,raw_cmd_base,raw_cmd_id,raw_abort,raw_data_ready,raw_cancel_ack,raw_status_ready} = '0;
    assign {codec_fence_valid,codec_fence_good} = '0;

    logic mmio_write, mmio_valid, mmio_ready, mmio_read_valid, mmio_read_ready;
    logic [11:0] mmio_address;
    logic [31:0] mmio_write_data, mmio_read_data;
    logic [3:0] mmio_write_keep;
    logic submit_valid, submit_ready, result_valid, result_ready, result_slot, result_key;
    logic [31:0] submit_tag, submit_bytes, submit_capacity, result_tag;
    logic [63:0] submit_pts, submit_source, submit_destination, result_pts;
    logic [7:0] result_status;
    logic [CW-1:0] produced, capacity, discard_left;
    logic reset_request, completer_idle, reset_requested, force_latched;
    typedef enum logic [1:0] {RUN, DRAIN, ACK} recovery_t;
    recovery_t recovery;
    typedef enum logic [3:0] {IDLE, READ_CMD, WAIT_CMD, TOKEN, FILL, PAD,
        HEAD, TAIL, FENCE, WAIT_FENCE, DISCARD, COMPLETE, FAULT} phase_t;
    phase_t phase;

    wire force_stop = recovery_request || requester_link_reset || force_latched;
    wire quiesce = reset || reset_request || recovery != RUN;
    wire stopping = quiesce || force_stop;
    wire reset_ack = !reset && recovery == ACK;
    assign codec_reset = !reset && reset_request && recovery == RUN;
    assign recovery_ack = force_stop && reset_ack;

    queued_codec_cq_cc completer (.reset(reset || requester_link_reset), .quiesce(force_stop), .*);
    queued_codec_bar #(
        .MAX_PACKET_BYTES(MAX_BYTES), .MAX_INPUT_PACKET_BYTES(INPUT_CAPACITY_BEATS*32),
        .INPUT_FOURCC(INPUT_FOURCC)
    ) bar (
        .platform_ready(bme && memory_ready && codec_link_ready),
        .scheduler_quiesce(stopping), .external_reset_request(reset_requested),
        .telemetry_epoch(), .telemetry_epoch_advance(), .telemetry_read_data(32'd0),
        .result_bytes(result_status == 0 ? 32'(produced) : 32'd0),
        .result_transferred(32'(produced)), .*
    );

    // Sample the bridge error before asserting flush. Its online signal
    // goes low on flush and returns only after the codec has drained memory.
    always_ff @(posedge clk) begin
        if (reset) begin
            recovery <= RUN;
            reset_requested <= 0;
            force_latched <= 0;
        end else begin
            reset_requested <= force_stop || codec_error || phase == FAULT;
            if (recovery_request || requester_link_reset) force_latched <= 1;
            else if (reset_ack) force_latched <= 0;
            case (recovery)
                RUN: if (reset_request) recovery <= DRAIN;
                DRAIN: if (phase == IDLE && codec_link_ready &&
                           (!force_stop || completer_idle || requester_link_reset)) recovery <= ACK;
                ACK: if (!reset_request) recovery <= RUN;
                default: recovery <= DRAIN;
            endcase
        end
    end

    wire shape_ok = submit_bytes == 4 && submit_capacity != 0 &&
                    submit_capacity <= MAX_BYTES && submit_source != 0 && submit_destination != 0;
    assign submit_ready = !stopping && phase == IDLE;
    assign result_valid = !stopping && phase == COMPLETE;
    assign hevc_valid = !stopping && phase == TOKEN;
    assign hevc_data = {32'h0000000f,224'd0,CAM3_REQUEST};
    assign hevc_last = 1;
    assign av1_ready = !stopping && (phase == FILL || phase == DISCARD);

    // Each MWr contains one aligned 32-byte line. Clocking a byte through
    // the shift register avoids a variable byte selector. Pad the terminal
    // line to the host-owned alignment before either RQ beat can be offered.
    logic [255:0] payload;
    logic [4:0] lane;
    logic end_seen, overflow;
    wire take_byte = phase == FILL && av1_valid && av1_ready;
    wire shift_byte = take_byte || (phase == PAD && !stopping);
    always_ff @(posedge clk) begin
        if (shift_byte) begin
            payload <= {phase == PAD ? 8'd0 : av1_data[7:0], payload[255:8]};
            lane <= lane + 1'b1;
        end else if (phase == IDLE) lane <= 0;
    end

    logic [63:5] address, destination, posted_address;
    logic [31:0] posted_word;
    logic posted, offered;
    wire read_header = phase == READ_CMD || phase == FENCE;
    wire request = read_header || phase == HEAD || phase == TAIL;
    // FLR blocks *new* offers. Preserve a held request, its second beat and
    // every outstanding nonposted completion until hard link reset. A soft
    // reset additionally fences all previous writes, even mid-frame.
    wire issue = bme && !force_stop && (!quiesce || phase == FENCE);
    assign rq_valid = !reset && !requester_link_reset && request && (offered || phase == TAIL || issue);
    assign rq_last = phase != HEAD;
    assign rq_keep = phase == HEAD ? 8'hff : 8'h0f;
    assign rq_user = phase == TAIL ? 62'd0 : phase == HEAD ? 62'hff : 62'h0f;
    wire [63:5] request_address = phase == FENCE || phase == WAIT_FENCE ? posted_address : address;
    wire [7:0] request_tag = phase == FENCE || phase == WAIT_FENCE ? FENCE_TAG : READ_TAG;
    wire [127:0] header = {24'd0,request_tag,17'd0,3'd0,phase == HEAD,
                           phase == HEAD ? 11'd8 : 11'd1,request_address,5'd0};
    assign rq_data = {phase == HEAD ? payload[127:0] : 128'd0,
                      phase == TAIL ? payload[255:128] : header};
    wire rq_fire = rq_valid && rq_ready;
    always_ff @(posedge clk)
        offered <= rq_valid && !rq_ready;

    // Commands and fences each read exactly one DWORD. Only a matching
    // terminal completion retires ownership. A malformed multi-beat or
    // split completion is drained and fails, never producing a token.
    logic bad_rc, matching_tail;
    wire rc_start = rc_user[32] && rc_data[71:64] == request_tag && rc_data[15:12] != 4'd6;
    wire rc_end = rc_user[34] || rc_user[38];
    wire rc_terminal = rc_end && (matching_tail || (rc_start && rc_data[30]));
    wire rc_good = !bad_rc && rc_start && rc_data[30] &&
                   !rc_user[42] && !rc_user[38] && !rc_user[33] && rc_user[34] &&
                   rc_user[37:35] == 3'd3 && rc_user[31:0] == 32'h0000f000 &&
                   rc_data[15:0] == {4'd0,request_address[11:5],5'd0} &&
                   rc_data[28:16] == 13'd4 && rc_data[46:32] == 15'd1 &&
                   rc_data[127:96] == (phase == WAIT_CMD ? CAM3_REQUEST : posted_word);
    always_ff @(posedge clk) begin
        if (phase != WAIT_CMD && phase != WAIT_FENCE) begin
            bad_rc <= 0;
            matching_tail <= 0;
        end else if (rc_valid) begin
            bad_rc <= 1;
            if (rc_start && rc_data[30]) matching_tail <= 1;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || requester_link_reset) begin
            phase <= IDLE;
            result_slot <= 0;
            posted <= 0;
        end else begin
            if (stopping) result_slot <= 0;
            else if (result_valid && result_ready) result_slot <= !result_slot;

            case (phase)
                IDLE: if (submit_valid && submit_ready) begin
                    result_tag <= submit_tag;
                    result_pts <= submit_pts;
                    result_key <= 0;
                    result_status <= shape_ok ? 8'd0 : 8'd1;
                    address <= submit_source[63:5];
                    destination <= submit_destination[63:5];
                    capacity <= submit_capacity[CW-1:0];
                    produced <= 0;
                    posted <= 0;
                    end_seen <= 0;
                    overflow <= 0;
                    phase <= shape_ok ? READ_CMD : COMPLETE;
                end
                READ_CMD: if (rq_fire) phase <= WAIT_CMD;
                          else if (stopping && !offered) phase <= IDLE;
                WAIT_CMD: if (rc_valid && rc_terminal) begin
                    if (stopping) phase <= IDLE;
                    else if (rc_good) begin
                        address <= destination;
                        phase <= TOKEN;
                    end else begin
                        result_status <= 8'd2;
                        phase <= COMPLETE;
                    end
                end
                TOKEN: if (stopping) phase <= IDLE;
                       else if (hevc_ready) phase <= FILL;
                FILL, PAD: if (stopping) phase <= posted && !force_stop ? FENCE : IDLE;
                           else if (shift_byte) begin
                    if (take_byte) begin
                        if (produced == 0) result_key <= av1_keyframe;
                        produced <= produced + 1'b1;
                        end_seen <= av1_last;
                        if (av1_last) phase <= PAD;
                        else if (produced + 1'b1 == capacity) begin
                            // A host capacity is always a multiple of 32.
                            // Post only the final in-bounds line, fence it
                            // and consume the rest without any further DMA.
                            overflow <= 1;
                            result_status <= 8'd4;
                            discard_left <= CW'(MAX_BYTES) - capacity;
                        end
                    end
                    if (lane == 31) phase <= HEAD;
                end
                HEAD: if (rq_fire) phase <= TAIL;
                      else if (stopping && !offered) phase <= posted && !force_stop ? FENCE : IDLE;
                TAIL: if (rq_fire) begin
                    posted <= 1;
                    posted_address <= address;
                    posted_word <= payload[31:0];
                    address <= address + 1'b1;
                    if (force_stop) phase <= IDLE;
                    else if (end_seen || overflow || stopping) phase <= FENCE;
                    else phase <= FILL;
                end
                FENCE: if (rq_fire) phase <= WAIT_FENCE;
                       else if (force_stop && !offered) phase <= IDLE;
                WAIT_FENCE: if (rc_valid && rc_terminal) begin
                    if (!rc_good) result_status <= 8'd5;
                    if (stopping) phase <= IDLE;
                    else if (overflow) phase <= discard_left == 0 ? FAULT : DISCARD;
                    else phase <= COMPLETE;
                end
                DISCARD: if (stopping) phase <= IDLE;
                         else if (av1_valid) begin
                    discard_left <= discard_left - 1'b1;
                    if (av1_last) phase <= COMPLETE;
                    else if (discard_left == 1) phase <= FAULT;
                end
                COMPLETE: if (stopping || result_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
