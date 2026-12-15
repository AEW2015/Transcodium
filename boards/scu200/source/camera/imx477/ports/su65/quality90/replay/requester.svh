    // A second SQ entry stays immutable until its result owner retires.
    // Start feeding it as soon as the first input has left this domain.
    // Its descriptor remains in the original BAR until it owns TX.
    logic prefetched;
    wire launch_rx = !stopping && !rx_fault && !rx_active && !prefetched &&
                     submit_valid && shape_ok && (phase == IDLE || phase == FILL);
    always_ff @(posedge clk) begin
        if (stopping || (submit_valid && submit_ready)) prefetched <= 0;
        else if (launch_rx && phase == FILL) prefetched <= 1;
    end

    logic [63:5] address, posted_address;
    logic [31:0] posted_word;
    logic posted, offered;
    logic rx_issue_valid, rx_word_valid;
    logic [63:5] rx_address;
    logic [2:0] rx_lines;
    logic [7:0] rx_tag;
    logic [255:0] rx_word;
    logic [255:0] input_rc_data;
    logic [42:0] input_rc_user;
    logic input_rc_valid;
    wire drop_reads = reset || requester_link_reset || reset_ack;
    always_ff @(posedge clk) begin
        input_rc_valid <= !drop_reads && phase != WAIT_FENCE && rc_valid;
        input_rc_data <= rc_data;
        input_rc_user <= rc_user;
    end

    // Keep arbitration outside the completion decoder. A held MRd
    // survives quiesce and wins over any new MWr. Posted headers keep
    // their tail. Stop issuing reads and drain all tags before a fence.
    wire rx_select = rx_offered || (phase == FILL && bme && rx_issue_valid &&
                                    !rx_fault && !stopping);
    wire tx_request = phase == HEAD || phase == TAIL || (phase == FENCE && !rx_pending);
    wire issue = bme && !force_stop && (!quiesce || phase == FENCE);
    assign rq_valid = !reset && !requester_link_reset &&
                      (rx_select || (tx_request && (offered || phase == TAIL || issue)));
    wire read_fire = rq_valid && rq_ready && rx_select;
    wire rq_fire = rq_valid && rq_ready && !rx_select;
    wire tx_head = phase == HEAD && !rx_select;
    assign rq_last = !tx_head;
    assign rq_keep = tx_head ? 8'hff : 8'h0f;
    assign rq_user = phase == TAIL ? 62'd0 : tx_head || rx_select ? 62'hff : 62'h0f;
    wire [63:5] request_address = rx_select ? rx_address :
        phase == FENCE || phase == WAIT_FENCE ? posted_address : address;
    wire [7:0] request_tag = rx_select ? rx_tag : tx_head ? 8'd0 : FENCE_TAG;
    wire [10:0] dwords = rx_select ? {5'd0,rx_lines,3'b0} : tx_head ? 11'd8 : 11'd1;
    wire [127:0] header = {24'd0,request_tag,20'd0,tx_head,dwords,request_address,5'd0};
    assign rq_data = {tx_head ? payload[127:0] : 128'd0,
                      phase == TAIL ? payload[255:128] : header};
    always_ff @(posedge clk) begin
        offered <= rq_valid && !rq_ready && !rx_select;
        rx_offered <= rq_valid && !rq_ready && rx_select;
    end
    assign hevc_valid = rx_word_valid && !stopping;
    assign hevc_data = {32'hffffffff,rx_word};
    i421_read_window #(.REQUESTS(READ_WINDOW), .FRAME_BYTES(FRAME_BYTES)) ingress (
        .clk, .reset(drop_reads), .start(launch_rx), .start_address(submit_source),
        .active(rx_active), .fault(rx_fault), .pending(rx_pending),
        .issue_valid(rx_issue_valid), .issue_ready(read_fire),
        .issue_address(rx_address), .issue_tag(rx_tag), .issue_lines(rx_lines),
        .rc_valid(input_rc_valid), .rc_data(input_rc_data), .rc_user(input_rc_user),
        .out_valid(rx_word_valid), .out_ready(hevc_ready && !stopping),
        .out_data(rx_word), .out_last(hevc_last)
    );

    // Tag 31 is reserved for one-DWORD readback of the final posted line.
