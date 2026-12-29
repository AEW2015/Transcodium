`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
// Gen3 x4 requester. The application beat contains four PCIe DWORDs.
module dma_bench_wide (
    input wire axi_clk, ddr_reset_n, ddr_trained,
    output wire ddr_fault,
    output wire [3:0] axi_awid, axi_arid, axi_awqos, axi_arqos,
    output wire [29:0] axi_awaddr, axi_araddr,
    output wire [7:0] axi_awlen, axi_arlen,
    output wire [2:0] axi_awsize, axi_arsize,
    output wire [1:0] axi_awburst, axi_arburst,
    output wire axi_awvalid, axi_arvalid, axi_wvalid, axi_wlast,
    input  wire axi_awready, axi_arready, axi_wready,
    output wire [255:0] axi_wdata,
    output wire [31:0] axi_wstrb,
    input  wire [3:0] axi_rid, axi_bid,
    input  wire [1:0] axi_rresp, axi_bresp,
    input  wire [255:0] axi_rdata,
    input  wire axi_rvalid, axi_rlast, axi_bvalid,
    output wire axi_rready, axi_bready,
`ifdef R7_TEST
    input wire hold_upper,
    output wire test_inputs_done,
    output wire test_pilot_last,
    output wire test_upper_full,
    output wire [5:0] test_cdc_words,
    output wire test_pilot_blocked,
`endif
    input  wire         clk, codec_clk, rst_n, credit_reset_n,
    input  wire         bar_write,
    input  wire [9:0]   bar_addr,
    input  wire [31:0]  bar_write_data,
    output reg  [31:0]  bar_read_data,
    input  wire         credit_init, credit_return,
    input  wire [11:0]  credit_nh,
    input  wire         rx_valid, rx_sop, rx_eop, rx_bad,
    output wire         rx_ready,
    input  wire [127:0] rx_data,
    input  wire         tx_ready,
    output wire         tx_valid, tx_sop, tx_eop,
    output reg  [127:0] tx_data
);

    localparam [7:0] PILOT_TAG = 8'd30;
    localparam [2:0] TX_PILOT_FENCE = 5;
    localparam [7:0] FENCE_TAG = 8'd31;
    localparam [2:0] IDLE = 0, START = 1, RUN = 2, DRAIN = 3, FENCE = 4, DONE = 5;
    localparam [2:0] TX_IDLE = 0, TX_WRITE = 1, TX_DATA = 2, TX_READ = 3, TX_FENCE = 4;

    reg [2:0] state, tx_state;
    wire busy = state == START || state == RUN || state == DRAIN || state == FENCE;
    wire measuring = state == RUN;
    wire reset_counters = !rst_n || state == START;
    reg [3:0] errors;
    reg [9:0] c2h_page, h2c_page;
    reg c2h_aligned, h2c_aligned;
    reg [31:0] duration;
    reg [15:0] requester;
    reg [4:0] tag_limit;
    reg [3:0] tag_mask;
    reg write_large;
    reg [1:0] read_size;
    reg write_bar, start_command;
    // Two same-edge samples of the identical command. Keep the result
    // handshake local and separate from the requester and pilot enables.
    (* syn_preserve=1 *) reg abort_command;
    (* syn_preserve=1 *) reg output_abort;
    reg [3:0] bar_word;
    reg [31:0] setup_value;
    reg config_good;

    always @(posedge clk) begin
        write_bar <= rst_n && bar_write && bar_addr[9:4] == 0;
        start_command <= rst_n && bar_write && bar_addr == 8 && bar_write_data[0];
        abort_command <= rst_n && bar_write && bar_addr == 8 && bar_write_data[1];
        output_abort <= rst_n && bar_write && bar_addr == 8 && bar_write_data[1];
        bar_word <= bar_addr[3:0];
        setup_value <= bar_write_data;
        tag_mask <= tag_limit[3:0] - 1'b1;
        config_good <= c2h_aligned && h2c_aligned && c2h_page != 0 && h2c_page != 0 &&
                       c2h_page != h2c_page && duration == 32'd1150976 && tag_limit == 16 && read_size == 0 && !write_large && !pilot_meta && !split;
    end

    reg [15:0] active;
    reg [127:0] check_data;
    reg [17:0] check_offset;
    reg [3:0] check_mask;
    reg tag_available;
    reg retire_pending;
    reg [3:0] retire_index;
    reg [12:0] tag_base [0:15];
    reg [8:0] tag_left [0:15];
    reg [3:0] next_tag, tx_tag;
    reg [14:0] write_block, read_block, next_write_block;
    reg [3:0] write_chunk;
    reg wrote_data, last_write;

    reg [11:0] credit_grants, credit_spent, credit_nh_q;
    reg credit_init_q, credit_return_q, credit_available;
    reg reads_drained;
    always @(posedge clk) begin
        {credit_init_q, credit_return_q, credit_nh_q} <= {credit_init, credit_return, credit_nh};
    end

    wire [8:0] read_words = 9'd32 << read_size;
    wire [3:0] next_chunk = write_chunk + 1'b1;
    localparam [14:0] PACKETS = 15'd8992;
    reg [15:0] reserved, filled;
    wire [3:0] oldest = input_block[3:0];
// Only the two 4 MiB host allocations can be addressed. Issue precisely
    // 8,992 non-crossing requests. Retain the original credit and tag logic.
    wire tx_fire = tx_valid && tx_ready;
    wire write_done = tx_fire && tx_state == TX_DATA && last_write;
    wire run_tx = measuring && !abort_command && !errors &&
                  (!split || (!encoder_fault && !pilot_overflow));
`ifdef R7_TEST
    assign test_inputs_done = measuring && all_inputs;
    assign test_pilot_last = pilot_valid && pilot_data[72];
    assign test_upper_full = output_full;
    assign test_cdc_words = encode.pilot.words.write_ptr - encode.pilot.words.read_ptr;
    assign test_pilot_blocked = encode.pilot.in_valid && !encode.pilot.in_ready;
    wire upper_allowed = !hold_upper;
`else
    wire upper_allowed = 1'b1;
`endif
    wire pilot_priority = split && pilot_pending;
    wire issue_pilot_fence = tx_state == TX_IDLE && run_tx && split &&
                             pilot_terminal && !pilot_issued && all_inputs &&
                             reads_drained && credit_available;
    wire choose_pilot = tx_state == TX_IDLE && run_tx && pilot_priority &&
                        !issue_pilot_fence;
    // Register the span comparisons and tag lookup before charging a credit.
    // A packet transition invalidates the prior selection for one cycle.
    reg can_read, can_write, can_fence;
    always @(posedge clk) begin
        can_read <= rst_n && tx_state == TX_IDLE && measuring && !reserved[next_tag] &&
                    tag_available && credit_available && read_block < PACKETS;
        can_write <= rst_n && tx_state == TX_IDLE && measuring &&
                     output_full && write_block < RESULT_PACKETS;
        // A read allocated on the last RUN cycle must reach the scoreboard
        // before the final fence. No new reads are admitted during DRAIN.
        can_fence <= rst_n && tx_state == TX_IDLE && state == DRAIN &&
                     reads_drained && credit_available && !pilot_wait;
    end
    wire issue_read = tx_state == TX_IDLE && run_tx && !(can_write && upper_allowed) && !pilot_priority &&
                      !issue_pilot_fence && can_read;
    wire issue_fence = tx_state == TX_IDLE && state == DRAIN && can_fence;
    always @(posedge clk) begin
        if (!rst_n) tx_state <= TX_IDLE;
        else case (tx_state)
            TX_IDLE: begin
                if (issue_fence) tx_state <= TX_FENCE;
                else if (issue_pilot_fence) tx_state <= TX_PILOT_FENCE;
                else if (choose_pilot || (run_tx && can_write && upper_allowed))
                    tx_state <= TX_WRITE;
                else if (issue_read) tx_state <= TX_READ;
            end
            TX_WRITE: if (tx_ready) tx_state <= TX_DATA;
            TX_DATA: if (tx_ready && last_write) tx_state <= TX_IDLE;
            default: if (tx_ready) tx_state <= TX_IDLE;
        endcase
    end

// A tag reserves one complete 128 B payload until the corresponding
    // posted write has been accepted. PCIe can return tags out of order.
    // Each completion puts its first DWORD in lane 3 of the header.
    // Preserve the same alignment on TX, including at split boundaries.
    wire [3:0] store_tag = check_offset[8:5];
    wire header_word = check_mask == 4'b0001;
    wire [6:0] body_addr = check_offset[8:2];
    wire [6:0] high_addr = header_word ? body_addr - 1'b1 : body_addr;
    (* syn_ramstyle="distributed" *) reg [31:0] first_word [0:15];
    (* syn_ramstyle="block_ram" *) reg [95:0] lower [0:127];
    (* syn_ramstyle="block_ram" *) reg [31:0] upper [0:127];
    // Keep DMA tag retirement independent of the result writer. The RAM
    // contains payload DWORD zero separately, then eight aligned slices.
    localparam [14:0] RESULT_PACKETS = 15'd4096;
    reg [31:0] returned_first;
    // Config bit 8 travels through the existing descriptor CDC.
    reg pilot_meta, split;
    reg tx_pilot;
    reg [63:0] generation;
    reg [63:0] pilot_frame_id;
    reg pilot_issued, pilot_wait, pilot_commit, pilot_failed;
    reg pilot_rx_valid, pilot_rx_context_ok;
    (* syn_preserve = 1 *) reg [3:0] pilot_cookie_equal;
    for (genvar b=0; b<4; b=b+1) begin : cookie_bytes
        always @(posedge clk)
            pilot_cookie_equal[b] <= rx_data_e[96+8*b+:8] == generation[8*b+:8];
    end

    wire pilot_valid, pilot_ready, pilot_retire, pilot_pending, pilot_terminal, pilot_overflow;
    wire [72:0] pilot_data;
    wire [14:0] pilot_block;
    wire [31:0] pilot_header;
    wire [127:0] pilot_body;
    always @(posedge clk) begin
        if (!rst_n) begin
            split <= 0;
            generation <= 0;
            pilot_frame_id <= 0;
            tx_pilot <= 0;
        end else begin
            if (write_bar && !busy && bar_word == 5) split <= setup_value[9];
            if (state == START && config_good) begin
                generation <= generation + 1'b1;
                pilot_frame_id <= frame_id;
            end
            if (tx_state == TX_IDLE) tx_pilot <= choose_pilot;
        end
    end

    // Abort, error or fault ends RUN on this edge. The FIFO can retire an unpublished
    // word on that edge; the writer still rejects it and TX keeps its
    // original abort checks. A new session requires the existing FIFO reset.
    wire pilot_retire_enable = measuring && split;
    pilot_packets pilot_writer (
        .clk, .clear(!rst_n || state == START || session_reset), .enable(run_tx && split),
        .retire_enable(pilot_retire_enable),
        .word_valid(pilot_valid), .word_data(pilot_data), .word_ready(pilot_ready),
        .word_retire(pilot_retire),
        .accepted(write_done && tx_pilot), .chunk(write_chunk),
        .generation, .frame_id(pilot_frame_id), .pending(pilot_pending),
        .terminal_sent(pilot_terminal), .overflow(pilot_overflow),
        .block_index(pilot_block), .header(pilot_header), .body(pilot_body)
    );
    always @(posedge clk) begin
        if (!rst_n) pilot_meta <= 0;
        else if (write_bar && !busy && bar_word == 5) pilot_meta <= setup_value[8];
    end
    reg [63:0] frame_id;
    reg [4:0] reset_count;
    wire session_reset = |reset_count;
    wire reset_request = write_bar && bar_word == 14 && setup_value[0] && !busy;

    always @(posedge clk) begin
        if (!rst_n) begin
            frame_id <= 0;
            reset_count <= 31;
        end else begin
            if (write_bar && !busy) begin
                if (bar_word == 12) frame_id[31:0] <= setup_value;
                if (bar_word == 13) frame_id[63:32] <= setup_value;
            end
            if (reset_request) reset_count <= 31;
            else if (session_reset) reset_count <= reset_count - 1'b1;
        end
    end

    reg [14:0] input_block;
    (* syn_preserve = 1 *) reg all_inputs, all_writes;
    reg [4:0] input_word;
    reg input_fetch, input_pending;
    (* syn_preserve = 1 *) reg input_retire;
    (* syn_preserve = 1 *) reg [31:0] input_data;
    reg [31:0] input_first;
    reg [127:0] input_slice;
    wire [4:0] slice_word = input_word - 1'b1;
    wire [6:0] fetch_addr = {oldest, slice_word[4:2]};
    wire [31:0] slice_data_in = input_word == 0 ? input_first :
                               input_slice[slice_word[1:0]*32+:32];
    wire input_ready, encoder_fault;
    wire input_valid = input_pending && measuring && !abort_command;
    wire input_take = input_valid && input_ready;
    wire consume_block = input_retire && input_word == 31;
    wire input_last = input_word == 31 && input_block == PACKETS - 1'b1;

    always @(posedge clk) begin
        input_first <= first_word[oldest];
        input_slice <= {upper[fetch_addr], lower[fetch_addr]};
        // Separate the completion RAM read and word selection from the
        // CDC RAM write. Hold the selected word until the FIFO accepts it.
        if (input_fetch) input_data <= slice_data_in;
        if (!rst_n || state == START) begin
            input_block <= 0;
            all_inputs <= 0;
            input_word <= 0;
            input_fetch <= 0;
            input_pending <= 0;
            input_retire <= 0;
        end else begin
            input_retire <= input_take;
            if (measuring) begin
                input_fetch <= !input_fetch && !input_pending && !input_retire &&
                               filled[oldest] && input_block < PACKETS;
                if (input_fetch) input_pending <= 1;
                if (input_take) input_pending <= 0;
            end
            // A registered FIFO acceptance retires the tag and address.
            if (input_retire) begin
                input_word <= input_word + 1'b1;
                if (consume_block) begin
                    input_block <= input_block + 1'b1;
                    all_inputs <= input_block == PACKETS - 1'b1;
                end
            end
        end
    end

    wire output_valid;
    (* syn_keep=1 *) wire output_ready;
    wire [31:0] output_data;
    // Capture one complete AXI-domain observation per successful generation.
    // A packet is immutable until accepted. The host reads it after DMA DONE
    // and before another command. Generation zero denotes no completed frame.
    wire [255:0] ddr_snapshot, stats_out;
    wire stats_reset_n = ddr_reset_n && rst_n;
    // Assert from the common reset, release each stats bank locally.
    // The streaming CDC below has its own source and sink release stages.
    (* async_reg="true", syn_preserve=1 *) reg [2:0] stats_source_rst_pipe, stats_sink_rst_pipe;
    always @(posedge axi_clk or negedge stats_reset_n)
        if (!stats_reset_n) stats_source_rst_pipe <= 0;
        else stats_source_rst_pipe <= {stats_source_rst_pipe[1:0],1'b1};
    always @(posedge clk or negedge stats_reset_n)
        if (!stats_reset_n) stats_sink_rst_pipe <= 0;
        else stats_sink_rst_pipe <= {stats_sink_rst_pipe[1:0],1'b1};
    reg [255:0] ddr_latched, ddr_sent;
    wire stats_valid, stats_ready;
    reg pending_stats;
    always @(posedge axi_clk or negedge stats_source_rst_pipe[2])
        if (!stats_source_rst_pipe[2]) begin
            ddr_sent <= 0;
            pending_stats <= 0;
        end else if (!pending_stats) begin
            if (ddr_snapshot[31:0] != ddr_sent[31:0]) begin
                pending_stats <= 1;
                ddr_sent <= ddr_snapshot;
            end
        end else if (stats_ready) pending_stats <= 0;
    // A distributed 4x256 FIFO gives the 250 MHz sink a registered
    // output instead of the unregistered EBR data-to-Q path.
    result_cdc #(.WIDTH(256),.ADDRESS_BITS(2)) ddr_stats (
        .reset_n(stats_reset_n),.source_clk(axi_clk),.source_valid(pending_stats),
        .source_data(ddr_sent),.source_ready(stats_ready),
        .sink_clk(clk),.sink_valid(stats_valid),.sink_ready(1'b1),.sink_data(stats_out));
    always @(posedge clk or negedge stats_sink_rst_pipe[2])
        if (!stats_sink_rst_pipe[2]) ddr_latched <= 0;
        else if (stats_valid) ddr_latched <= stats_out;
    lpc7_encode encode (
        .axi_clk,.ddr_reset_n,.ddr_trained,.ddr_fault,.ddr_snapshot,
        .axi_awid,.axi_arid,.axi_awqos,.axi_arqos,.axi_awaddr,.axi_araddr,.axi_awlen,.axi_arlen,.axi_awsize,.axi_arsize,.axi_awburst,.axi_arburst,.axi_awvalid,.axi_arvalid,.axi_wvalid,.axi_wlast,.axi_awready,.axi_arready,.axi_wready,.axi_wdata,.axi_wstrb,.axi_rid,.axi_bid,.axi_rresp,.axi_bresp,.axi_rdata,.axi_rvalid,.axi_rlast,.axi_bvalid,.axi_rready,.axi_bready,
        .cam_clk(clk), .codec_clk(codec_clk), .reset_n(rst_n),
        .camera_begin(state == START && config_good), .camera_abort(1'b0),
        .clear(session_reset), .frame_id(frame_id), .capture_ticks({62'd0,split,pilot_meta && !split}),
        .camera_valid(input_valid), .camera_last(input_last),
        .camera_data(input_data), .camera_ready(input_ready),
        .busy(), .done(), .fault(encoder_fault), .out_valid(output_valid),
        .pilot_valid, .pilot_data, .pilot_ready(pilot_retire),
        .out_last(), .out_data(output_data), .out_ready(output_ready)
    );

    // Store PCIe-aligned payload slices. Keep every committed slice stable
    // while the requester is stalled and prefetch the next slice on a TX beat.
    reg output_full;
    reg [4:0] output_word;
    reg [31:0] output_header;
    reg [95:0] output_history;
    (* syn_ramstyle="distributed" *) reg [127:0] output_slices [0:7];
    reg [127:0] output_body;
    wire [2:0] output_fetch = tx_state == TX_DATA ?
                            (tx_ready ? next_chunk[2:0] : write_chunk[2:0]) : 3'd0;
    wire [2:0] output_group = output_word[4:2] - 1'b1;
    wire final_word = output_word == 31;
    wire slice_complete = final_word || (output_word[1:0] == 0 && output_word != 0);
    wire [2:0] slice_index = final_word ? 3'd7 : output_group;
    wire [127:0] slice_data = final_word ? {32'd0, output_data, output_history[95:32]} :
                                         {output_data, output_history};
    assign output_ready = measuring && !output_full && !output_abort;
    always @(posedge clk) begin
        output_body <= output_slices[output_fetch];
        if (output_valid && output_ready) begin
            output_history <= {output_data, output_history[95:32]};
            if (output_word == 0) output_header <= output_data;
            if (slice_complete) output_slices[slice_index] <= slice_data;
        end
        if (!rst_n || state == START) begin
            output_full <= 0;
            output_word <= 0;
        end else if (output_valid && output_ready) begin
            output_word <= output_word + 1'b1;
            if (output_word == 31) output_full <= 1;
        end else if (write_done && !tx_pilot) output_full <= 0;
    end

    always @(posedge clk) begin
        if (header_word && check_offset[4:0] == 0)
            first_word[store_tag] <= check_data[31:0];
        if (check_mask[2]) lower[body_addr] <= check_data[95:0];
        if (check_mask[3] || (header_word && check_offset[4:0] == 16))
            upper[high_addr] <= header_word ? check_data[31:0] : check_data[127:96];
        if (tx_fire && tx_state == TX_WRITE && !tx_pilot && write_block == 0)
            returned_first <= output_header;
        if (!rst_n || state == START) begin
            reserved <= 0;
            filled <= 0;
        end else begin
            if (issue_read) reserved[next_tag] <= 1;
            if (retire_pending) filled[retire_index] <= 1;
            if (consume_block) begin
                filled[oldest] <= 0;
                reserved[oldest] <= 0;
            end
        end
    end

    // Prepare the next address during the payload. The last handshake
    // only commits it, so starting the next packet does not wait on a carry.
    always @(posedge clk)
        next_write_block <= write_block + 15'd1;

    assign tx_valid = tx_state != TX_IDLE;
    assign tx_sop = tx_state == TX_WRITE || tx_state == TX_READ || tx_state == TX_FENCE || tx_state == TX_PILOT_FENCE;
    assign tx_eop = tx_state == TX_READ || tx_state == TX_FENCE || tx_state == TX_PILOT_FENCE ||
                    (tx_state == TX_DATA && last_write);

    function [31:0] swap_bytes(input [31:0] word);
        swap_bytes = {word[7:0], word[15:8], word[23:16], word[31:24]};
    endfunction

    function [31:0] header0(input [8:0] length, input [7:0] format_type);
        header0 = {length[7:0], 7'b0, length[8], 8'b0, format_type};
    endfunction

    wire [15:0] requester_wire = {requester[7:0], requester[15:8]};
    always @* begin
        case (tx_state)
            TX_WRITE: tx_data = {tx_pilot ? pilot_header : output_header,
                                  swap_bytes({c2h_page, tx_pilot ? pilot_block : write_block, 7'b0}),
                                  8'hff, 8'b0, requester_wire,
                                  header0(write_large ? 9'd64 : 9'd32, 8'h40)};
            TX_DATA: tx_data = tx_pilot ? pilot_body : output_body;
            TX_READ: tx_data = {32'b0, swap_bytes({h2c_page, read_block, 7'b0}),
                                 8'hff, 4'b0, tx_tag, requester_wire,
                                 header0(read_words, 8'h00)};
            TX_PILOT_FENCE: tx_data = {32'b0, swap_bytes({c2h_page, 15'd4096, 7'b0}),
                                       8'h0f, PILOT_TAG, requester_wire, header0(9'd1, 8'h00)};
            TX_FENCE: tx_data = {32'b0, swap_bytes({c2h_page, 22'b0}),
                                  8'h0f, FENCE_TAG, requester_wire, header0(9'd1, 8'h00)};
            default: tx_data = 0;
        endcase
    end

    // Each total wraps independently. The difference is the available
    // credit count modulo 4096, which cannot reach a full modulus.
    // The TX state machine has a header cycle between scheduling slots.
    always @(posedge clk) begin
        credit_available <= credit_reset_n && credit_grants != credit_spent;
        if (!credit_reset_n) begin
            credit_grants <= 0;
            credit_spent <= 0;
        end else if (credit_init_q) begin
            credit_grants <= credit_nh_q;
            credit_spent <= 0;
        end else begin
            if (credit_return_q) credit_grants <= credit_grants + credit_nh_q;
            if (issue_read || issue_fence || issue_pilot_fence) credit_spent <= credit_spent + 1'b1;
        end
    end

    reg rx_valid_q, rx_sop_q, rx_eop_q, rx_bad_q, rx_measure_q;
    reg [127:0] rx_data_q;
    always @(posedge clk) begin
        rx_valid_q <= rst_n && rx_valid && rx_ready;
        {rx_sop_q, rx_eop_q, rx_bad_q, rx_data_q} <= {rx_sop, rx_eop, rx_bad, rx_data};
        rx_measure_q <= measuring;
    end

    wire [31:0] dw0 = rx_data_q[31:0];
    wire [31:0] dw1 = rx_data_q[63:32];
    wire [31:0] dw2 = rx_data_q[95:64];
    wire [3:0] incoming_tag = dw2[19:16];
    wire [9:0] incoming_length = {dw0[17:16], dw0[31:24]};
    wire [11:0] incoming_bytes = {dw1[19:16], dw1[31:24]};
    wire [8:0] incoming_words = incoming_bytes[10:2];

    reg rx_valid_d, rx_sop_d, rx_eop_d, rx_bad_d, rx_measure_d;
    reg [127:0] rx_data_d;
    reg [7:0] completion_tag;
    reg [9:0] length_words;
    reg [8:0] byte_count_words, expected_left, left_after;
    reg [7:0] progress;
    reg [12:0] base;
    reg [6:0] lower_address;
    reg header_routing_ok, header_size_ok, tag_active;
    wire header_ok = header_routing_ok && header_size_ok;
    reg allocate_pending, commit_pending;
    reg [3:0] allocate_index, commit_index;
    reg [12:0] allocate_base;
    reg [8:0] allocate_words, commit_words;
    wire [17:0] completion_offset = {base, 5'b0} | {10'b0, progress};
    reg rx_valid_e, rx_sop_e, rx_eop_e, rx_bad_e, rx_measure_e;
    reg [127:0] rx_data_e;
    reg [7:0] completion_tag_e;
    reg [8:0] left_after_e, initial_body_words;
    reg [17:0] completion_offset_e, initial_body_offset;
    reg normal_header, fence, pilot_fence, fence_header_ok;
    wire [3:0] tag_index = completion_tag_e[3:0];
    wire commit_header = rx_valid_e && rx_sop_e && !fence && !pilot_fence && normal_header;

    always @(posedge clk) begin
        {rx_valid_e, rx_sop_e, rx_eop_e, rx_bad_e, rx_measure_e, rx_data_e} <=
            {rx_valid_d, rx_sop_d, rx_eop_d, rx_bad_d, rx_measure_d, rx_data_d};
        {completion_tag_e, completion_offset_e, left_after_e} <=
            {completion_tag, completion_offset, left_after};
        initial_body_words <= length_words[8:0] - 1'b1;
        initial_body_offset <= {completion_offset[17:8], completion_offset[7:0] + 8'd1};
        normal_header <= header_ok && tag_active && byte_count_words == expected_left &&
                         lower_address == {completion_offset[4:0], 2'b00} &&
                         rx_eop_d == (length_words == 1);
        fence <= rx_sop_d && completion_tag == FENCE_TAG;
        pilot_fence <= rx_sop_d && completion_tag == PILOT_TAG;
        fence_header_ok <= header_ok && rx_eop_d && length_words == 1 &&
                           byte_count_words == 1 && lower_address == 0;
    end

    // Only consecutive headers for the same tag need to wait for the
    // tag-table write. Payload beats and other tags still flow every cycle.
    wire [3:0] raw_tag = rx_data[83:80];
    wire [15:0] blocked_tags;
    assign rx_ready = !rx_sop || !blocked_tags[raw_tag];
    for (genvar entry = 0; entry < 16; entry = entry + 1) begin : header_hazard
        localparam [3:0] TAG = entry;
        reg blocked;
        reg [2:0] recent;
        wire start_header = rx_valid && rx_sop && raw_tag == TAG && !blocked;
        assign blocked_tags[entry] = blocked;

        always @(posedge clk) begin
            recent <= rst_n ? {recent[1:0], start_header} : 3'b0;
            blocked <= rst_n && (|recent || start_header);
        end
    end

    always @(posedge clk) begin
        rx_valid_d <= rst_n && rx_valid_q;
        {rx_sop_d, rx_eop_d, rx_bad_d, rx_measure_d, rx_data_d} <=
            {rx_sop_q, rx_eop_q, rx_bad_q, rx_measure_q, rx_data_q};
        completion_tag <= dw2[23:16];
        length_words <= incoming_length;
        byte_count_words <= incoming_words;
        lower_address <= dw2[30:24];
        progress <= read_words[7:0] - incoming_words[7:0];
        left_after <= incoming_words - incoming_length[8:0];
        base <= tag_base[incoming_tag];
        expected_left <= tag_left[incoming_tag];
        tag_active <= active[incoming_tag] && dw2[23:20] == 0;
        header_routing_ok <= !rx_bad_q && dw0[7:0] == 8'h4a && !(|dw0[23:22]) &&
                             !(|dw1[23:20]) && dw2[15:0] == requester_wire;
        header_size_ok <= incoming_bytes != 0 && incoming_bytes <= 1024 &&
                          incoming_bytes[1:0] == 0 && incoming_length != 0 &&
                          incoming_length <= {1'b0, incoming_words} &&
                          (dw2[23:16] == FENCE_TAG || dw2[23:16] == PILOT_TAG ||
                           ((incoming_words == 32 || incoming_words == 16) &&
                            (incoming_length == 32 || incoming_length == 16)));
    end

    reg packet_active, packet_retires;
    reg [3:0] packet_tag;
    reg [8:0] packet_left;
    reg [17:0] packet_offset;
    wire body_end = packet_left <= 4;
    wire body_ok = packet_active && rx_eop_e == body_end;
    wire [2:0] body_words = body_end ? packet_left[2:0] : 3'd4;

    always @(posedge clk) begin
        // The next scheduling slot occurs after the MRd header. Include
        // the allocation that is still on its way to the active bitmap.
        tag_available <= !(active[next_tag] ||
                           (allocate_pending && allocate_index == next_tag));
        reads_drained <= active == 0 && !allocate_pending;
        allocate_pending <= rst_n && issue_read;
        {allocate_index, allocate_base, allocate_words} <= {next_tag, read_block[12:0], read_words};
        commit_pending <= rst_n && commit_header;
        {commit_index, commit_words} <= {tag_index, left_after_e};
        retire_pending <= rst_n && rx_valid_e &&
            (rx_sop_e ? commit_header && rx_eop_e && left_after_e == 0 :
                        body_ok && body_end && packet_retires);
        retire_index <= rx_sop_e ? tag_index : packet_tag;
    end



    reg [2:0] h2c_amount;
    reg fence_done, fence_ok;
    wire [17:0] next_packet_offset = {packet_offset[17:8], packet_offset[7:0] + 8'd4};


    always @(posedge clk) begin
        // Invalid data is ignored by the mask. Sampling the data bank
        // unconditionally keeps header validation off 128 flop enables.
        check_data <= {rx_data_e[127:32], rx_sop_e ? rx_data_e[127:96] : rx_data_e[31:0]};
        check_offset <= rx_sop_e ? completion_offset_e : packet_offset;
        check_mask <= 0;
        h2c_amount <= 0;
        fence_done <= rst_n && rx_valid_e && fence && state == FENCE;
        fence_ok <= fence_header_ok && (!wrote_data || rx_data_e[127:96] == returned_first);
        if (rst_n && rx_valid_e && !fence && !pilot_fence) begin
            if (rx_sop_e && normal_header) begin
                check_mask <= 4'b0001;
                if (rx_measure_e) h2c_amount <= 1;
            end else if (!rx_sop_e && body_ok) begin
                check_mask <= {body_words >= 4, body_words >= 3, body_words >= 2, 1'b1};
                if (rx_measure_e) h2c_amount <= body_words;
            end
        end
    end

    wire [33:0] c2h_words, h2c_words;
    // Mirror the counters on their exact load/advance/hold enables.
    // Keep both 15-bit comparisons off the state and error input cones.
    wire last_cycle = all_writes && all_inputs && (!split || pilot_commit);
    // Wait out an issued pilot read even on abort. The tag cannot be reused
    // by a later generation until this completion is retired.
    always @(posedge clk) begin
        if (!rst_n || state == START || session_reset) begin
            {pilot_issued, pilot_wait, pilot_commit, pilot_failed} <= 0;
            {pilot_rx_valid, pilot_rx_context_ok} <= 0;
        end else begin
            pilot_rx_valid <= split && rx_valid_e && pilot_fence;
            // An adjacent response cannot reuse the already consumed tag.
            pilot_rx_context_ok <= pilot_wait && !pilot_rx_valid &&
                                   fence_header_ok && !packet_active;
            if (issue_pilot_fence) begin
                pilot_issued <= 1;
                pilot_wait <= 1;
            end
            if (pilot_rx_valid) begin
                pilot_wait <= 0;
                if (pilot_rx_context_ok && (&pilot_cookie_equal)) begin
                    if (run_tx && !pilot_failed) pilot_commit <= 1;
                end else pilot_failed <= 1;
            end
        end
    end
    // synthesis translate_off
    always @(posedge clk) if (rst_n && measuring) begin
        if (all_inputs !== (input_block == PACKETS)) $fatal(1, "input retirement mismatch");
        if (all_writes !== (write_block == RESULT_PACKETS)) $fatal(1, "write retirement mismatch");
    end
    // synthesis translate_on
    reg [2:0] c2h_amount;
    dma_wide_counter count_c2h (.clk(clk), .load(reset_counters),
                                .amount(c2h_amount), .value(c2h_words));
    dma_wide_counter count_h2c (.clk(clk), .load(reset_counters),
                                .amount(h2c_amount), .value(h2c_words));
    always @(posedge clk) begin
        c2h_amount <= measuring && tx_fire ?
                      (tx_state == TX_WRITE ? 3'd1 :
                       tx_state == TX_DATA ? (last_write ? 3'd3 : 3'd4) : 3'd0) : 3'd0;

    end

    // Predecode the read address while dma_bar resolves the requester.
    // Status is sampled live by the original register_value register.
    (* syn_preserve=1 *) reg [20:0] bar_match_q;
    always @(posedge clk) begin
        bar_match_q[0] <= bar_addr == 10'd0;
        bar_match_q[1] <= bar_addr == 10'd1;
        bar_match_q[2] <= bar_addr == 10'd6;
        bar_match_q[3] <= bar_addr == 10'd7;
        bar_match_q[4] <= bar_addr == 10'd9;
        bar_match_q[5] <= bar_addr == 10'd10;
        bar_match_q[6] <= bar_addr == 10'd11;
        bar_match_q[7] <= bar_addr == 10'd12;
        bar_match_q[8] <= bar_addr == 10'd13;
        bar_match_q[9] <= bar_addr == 10'd15;
        bar_match_q[10] <= bar_addr == 10'd16;
        bar_match_q[11] <= bar_addr == 10'd17;
        bar_match_q[12] <= bar_addr == 10'd14;
        bar_match_q[13] <= bar_addr == 10'd32;
        bar_match_q[14] <= bar_addr == 10'd33;
        bar_match_q[15] <= bar_addr == 10'd34;
        bar_match_q[16] <= bar_addr == 10'd35;
        bar_match_q[17] <= bar_addr == 10'd36;
        bar_match_q[18] <= bar_addr == 10'd37;
        bar_match_q[19] <= bar_addr == 10'd38;
        bar_match_q[20] <= bar_addr == 10'd39;
    end
    always @* begin
        bar_read_data =
            ({32{bar_match_q[0]}} & 32'h32415643) |
            ({32{bar_match_q[1]}} & {24'b0, errors, 2'b0, state == DONE, busy}) |
            ({32{bar_match_q[2]}} & c2h_words[31:0]) |
            ({32{bar_match_q[3]}} & h2c_words[31:0]) |
            ({32{bar_match_q[4]}} & 32'd16) |
            ({32{bar_match_q[5]}} & {30'b0, c2h_words[33:32]}) |
            ({32{bar_match_q[6]}} & {30'b0, h2c_words[33:32]}) |
            ({32{bar_match_q[7]}} & frame_id[31:0]) |
            ({32{bar_match_q[8]}} & frame_id[63:32]) |
            ({32{bar_match_q[9]}} & {29'b0, pilot_failed, pilot_wait, pilot_commit}) |
            ({32{bar_match_q[10]}} & generation[31:0]) |
            ({32{bar_match_q[11]}} & generation[63:32]) |
            ({32{bar_match_q[12]}} & {31'b0, session_reset}) |
            ({32{bar_match_q[13]}} & ddr_latched[0+:32]) |
            ({32{bar_match_q[14]}} & ddr_latched[32+:32]) |
            ({32{bar_match_q[15]}} & ddr_latched[64+:32]) |
            ({32{bar_match_q[16]}} & ddr_latched[96+:32]) |
            ({32{bar_match_q[17]}} & ddr_latched[128+:32]) |
            ({32{bar_match_q[18]}} & ddr_latched[160+:32]) |
            ({32{bar_match_q[19]}} & ddr_latched[192+:32]) |
            ({32{bar_match_q[20]}} & ddr_latched[224+:32]);
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            state <= IDLE;
            errors <= 0;
            active <= 0;
            packet_active <= 0;
            write_block <= 0;
            all_writes <= 0;
            read_block <= 0;
            next_tag <= 0;
            wrote_data <= 0;
            last_write <= 0;
            {c2h_page, h2c_page, c2h_aligned, h2c_aligned, duration} <= 0;
            {requester, read_size, write_large, tag_limit} <= 0;
        end else begin
            if (write_bar && !busy) begin
                case (bar_word)
                    2: {c2h_page, c2h_aligned} <= {setup_value[31:22], setup_value[21:0] == 0};
                    3: {h2c_page, h2c_aligned} <= {setup_value[31:22], setup_value[21:0] == 0};
                    4: duration <= setup_value;
                    5: {requester, tag_limit, read_size, write_large} <=
                           {setup_value[31:16], setup_value[7:0]};
                    default: ;
                endcase
            end
            if (!busy && start_command && !session_reset)
                state <= START;
            if (state == START) begin
                active <= 0;
                packet_active <= 0;
                write_block <= 0;
                all_writes <= 0;
                read_block <= 0;
                next_tag <= 0;
                wrote_data <= 0;
                errors <= config_good ? 4'b0 : 4'b1000;
                state <= config_good ? RUN : DONE;
            end else if (measuring && (last_cycle || abort_command || encoder_fault || |errors ||
                                       (split && (pilot_failed || pilot_overflow)))) begin
                state <= DRAIN;
                if (!last_cycle) errors[3] <= 1;
            end
            if (allocate_pending) begin
                active[allocate_index] <= 1;
                tag_base[allocate_index] <= allocate_base;
                tag_left[allocate_index] <= allocate_words;
            end
            if (commit_pending)
                tag_left[commit_index] <= commit_words;
            if (retire_pending)
                active[retire_index] <= 0;

            if (tx_fire) begin
                case (tx_state)
                    TX_WRITE: begin
                        if (!tx_pilot) wrote_data <= 1;
                        write_chunk <= 0;
                        last_write <= 0;
                    end
                    TX_DATA: begin
                        write_chunk <= next_chunk;
                        last_write <= write_chunk == (write_large ? 4'd14 : 4'd6);
                        if (last_write && !tx_pilot) begin
                            write_block <= next_write_block;
                            all_writes <= next_write_block == RESULT_PACKETS;
                        end
                    end
                    TX_READ: begin
                        read_block <= read_block + 15'd1;
                    end
                    default: ;
                endcase
            end
            if (issue_read) begin
                tx_tag <= next_tag;
                next_tag <= (next_tag + 4'd1) & tag_mask;
            end
            if (issue_fence) state <= FENCE;

            if (fence_done) begin
                state <= DONE;
                if (!fence_ok) errors[2] <= 1;
            end

            if (rx_valid_e && !fence && !(split && pilot_fence)) begin
                if (rx_sop_e) begin
                    if (packet_active || !normal_header) errors[0] <= 1;
                    packet_active <= normal_header && !rx_eop_e;
                    packet_tag <= tag_index;
                    packet_left <= initial_body_words;
                    packet_offset <= initial_body_offset;
                    packet_retires <= left_after_e == 0;
                end else begin
                    if (!body_ok || rx_bad_e) errors[0] <= 1;
                    packet_offset <= next_packet_offset;
                    packet_left <= packet_left - 9'd4;
                    if (rx_eop_e || body_end) begin
                        packet_active <= 0;
                    end
                end
            end
        end
    end
endmodule

// A short carry chain accepts up to four DWORDs on every clock.
// A registered carry steps the upper bytes on the following cycle.
module dma_wide_counter (
    input wire clk, load,
    input wire [2:0] amount,
    output wire [33:0] value
);
    reg [7:0] low;
    reg carry;
    wire [8:0] next_low = {1'b0, low} + {6'b0, amount};
    wire [31:0] high;
    always @(posedge clk)
        if (load) {carry, low} <= 0;
        else      {carry, low} <= next_low;
    dma_counter upper (.clk(clk), .load(load), .step(carry),
                       .initial_value(32'b0), .value(high));
    assign value = {high[25:0], low};
endmodule
