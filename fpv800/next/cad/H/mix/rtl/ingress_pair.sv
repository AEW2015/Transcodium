`timescale 1ns/1ps
// FPGA-attached LPDDR4 stores the previous reconstruction. Input is padded I420 in AV1 block order.
module ingress_pair #(
    parameter bit WITH_DDR = 1,
    parameter bit WITH_CAMERA = 1,
    parameter integer CAMERA_WORDS = 8192
) (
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
    output wire [255:0] ddr_snapshot,
    input  logic clk, reset, fault,
    input  logic frame_valid,
    output logic frame_ready,
    input  logic [1:0] frame_mode,             // 0 host, 1 DDR, 2 YUYV
    input  logic [63:0] frame_id, capture_ticks,
    input  logic [31:0] base_addr,
    input  logic host_valid, host_last,
    output logic host_ready,
    input  logic [31:0] host_data,
    input  logic camera_valid, camera_last,
    output logic camera_ready,
    input  logic [63:0] camera_data,
    output logic [15:0] queued_words,
    output logic arvalid,
    input  logic arready,
    output logic [31:0] araddr,
    output logic [7:0] arlen,
    output logic [2:0] arsize,
    output logic [1:0] arburst,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [1:0] rresp,
    input  logic rlast,
    output logic out_valid, out_last, out_key,
    input  logic out_ready,
    output logic [63:0] out_data,
    input logic pilot_ready,
    output logic pilot_valid, pilot_last,
    output logic [7:0] pilot_byte, pilot_q,
    output logic input_certified,
    output logic error
);
    // One standard LPC7 request per native picture. Host bit 61 requests
    // a key. The new generation becomes visible after complete readback and a commit acknowledgment.
    typedef enum logic [3:0] {IDLE,INPUT_FRAME,PADDING,DRAIN,FETCH,
        SHIFT_BYTE,SEND,CHECK_LO,CHECK_HI,FOOT_ID,FOOT_INFO,WAIT_RAM,VALIDATE,WAIT_ACK} state_t;
    state_t state;
    logic [63:0] id;
    logic [19:0] total;
    logic [12:0] blk,blocks;
    logic have_last,last_size,coding;
    // Fixed transport schedule. Pixel data and reference storage are unchanged.
    localparam logic [7:0] pad_words = 8'd64;
    localparam logic [15:0] prefix_words = 16'd61440;
    logic [7:0] word_index;
    wire is_sample = word_index < 96;
    wire [7:0] end_of_record = 8'd95 + pad_words[7:0];
    logic first_ok, frame_ok;
    logic [15:0] prefix_left;
    wire prefix_active = prefix_left != 0;

    logic [4:0] sb_x_last,sb_y_last;
    logic [15:0] step_q12,budget;
    logic key,bad;
    wire store_ready;
    (* async_reg="true", syn_preserve=1 *) logic [1:0] port_release;
    always_ff @(posedge clk or negedge ddr_reset_n)
        if (!ddr_reset_n) port_release <= 0;
        else port_release <= {port_release[0],1'b1};
    wire run = !reset && !fault && !bad && !ddr_fault && port_release[1];
    assign error = bad || fault || ddr_fault;
    assign frame_ready = run && state == IDLE && store_ready;
    assign input_certified = state == DRAIN;
    assign {pilot_valid,pilot_last,pilot_byte,pilot_q,camera_ready,queued_words} = '0;
    assign {arvalid,araddr,arlen,arsize,arburst,rready} = '0;
    wire pixel_ready,invalid,complete,available,start,row_valid;
    wire [127:0] pixels,wr_data;
    wire [10:0] block_x,block_y;
    wire [1:0] plane;
    wire byte_valid,byte_last,byte_abort,wr_valid,rd_ready;
    wire [7:0] byte_data;
    wire lane_reset = !run || !coding;
    wire [1:0] pixel_plane = word_index < 64 ? 0 : word_index < 80 ? 1 : 2;
    assign host_ready = run && (state == PADDING || (state == INPUT_FRAME && (!is_sample || pixel_ready)));
    wire accept = host_valid && host_ready;
    wire [127:0] rd_data;
    wire rd_valid,wr_ready,drained;
    // The PCIe command and memory descriptor transfer on the same clock.
    // Invalid descriptors are rejected locally without opening a generation.
    wire descriptor_ok = frame_mode == 0 && capture_ticks == 0 &&
                         frame_id[63:62] == 0 && frame_id[58:57] == 0 &&
                         (frame_id[61] || (have_last && last_size == frame_id[56]));
    wire submit = frame_valid && frame_ready && descriptor_ok;
    wire commit_ready, commit_done, store_busy;
    wire [31:0] starvation, write_stalls, drain_wait;
    wire [17:0] reads_consumed, writes_accepted;
    wire [127:0] read_check, write_check;
    logic checks_ok;
    wire publish = state == VALIDATE && run && checks_ok && !prefix_active;
    wire [7:0] error_code;
    wire committed_valid, committed_bank;
    wire [2:0] committed_profile;
    wire [31:0] generation, prior_beats, verify_beats, write_beats;
    wire [31:0] prior_bursts, verify_bursts, write_bursts, write_replies;
    wire [31:0] read_wait, write_wait, max_first_latency;
    wire [6:0] max_prefetch, max_gather;
    wire [31:0] fifo_hold, fifo_empty, first_latency;
    wire latency_valid, latency_verify;
    // Unmodified AXI-domain counters. They cross into the PCIe registers
    // only through the ddr_stats snapshot FIFO at the requester.
    assign ddr_snapshot = {write_wait, read_wait, max_first_latency, write_replies,
                           verify_beats, write_beats, prior_beats, generation};
    wire [3:0] selected;
    wire [15:0] baseline_sad, best_sad, selected_sad;
    wire [127:0] src_row;
    wire src_valid, src_ready;
    wire motion_enable = id[55:48] != 8'hff;
    wire [3:0] rate_hint;
    logic [7:0] gain;
    // Default 2. Codes 1..127 select 0..126. Bit 55 adds bit pressure.
    // Subsample at block launch inside aligned_sad, never during a search.
    always_ff @(posedge clk)
        gain <= (id[54:48]==0 ? 8'd2 : {1'b0,id[54:48]}-8'd1)
              + (id[55] ? {3'b0,rate_hint,1'b0} : 8'b0);
    wire pair_checks_ok;
    motion_axi memory (
        .motion_enable,.min_gain_per_sample(gain),.cost_code(id[47:44]),.rate_hint,.src_valid,.src_ready,.src_row,
        .selected,.baseline_sad,.best_sad,.selected_sad,
        .pair_checks_ok,.prediction_check(),.pair_requests(),.prediction_stalls(),
        .codec_clk(clk), .axi_clk, .reset_n(ddr_reset_n), .trained(ddr_trained),
        .frame_valid(submit), .frame_ready(store_ready), .key(frame_id[61]),
        .profile(frame_id[58:56]), .abort_frame(store_busy && (reset || fault || bad)),
        .commit_valid(publish), .commit_ready, .commit_done, .busy(store_busy), .fault(ddr_fault),
        .rd_ready,.wr_valid,.wr_data,.rd_data,.rd_valid,.wr_ready,.drained,
        .starvation,.write_stalls,.drain_wait,.reads_consumed,.writes_accepted,
        .read_check,.write_check,.error_code,.committed_valid,.committed_bank,
        .committed_profile,.generation,.prior_beats,.verify_beats,.write_beats,
        .prior_bursts,.verify_bursts,.write_bursts,.write_replies,.read_wait,.write_wait,
        .max_first_latency,.max_prefetch,.max_gather,.fifo_hold,.fifo_empty,
        .first_latency,.latency_valid,.latency_verify,
        .axi_awid,.axi_arid,.axi_awqos,.axi_arqos,.axi_awaddr,.axi_araddr,.axi_awlen,.axi_arlen,.axi_awsize,.axi_arsize,.axi_awburst,.axi_arburst,.axi_awvalid,.axi_arvalid,.axi_wvalid,.axi_wlast,.axi_awready,.axi_arready,.axi_wready,.axi_wdata,.axi_wstrb,.axi_rid,.axi_bid,.axi_rresp,.axi_bresp,.axi_rdata,.axi_rvalid,.axi_rlast,.axi_bvalid,.axi_rready,.axi_bready
    );
    // The outgoing write check also guards use of the previous generation. Every replacement
    // contributes in order. This register has no path back to the encoder.
    logic [127:0] check_q,check_data;
    logic check_enable;
    always_ff @(posedge clk) begin
        check_data <= wr_data;
        check_enable <= wr_valid && wr_ready;
        if (reset || (frame_valid && frame_ready)) check_q <= 0;
        else if (check_enable)
            check_q <= {check_q[126:0],1'b0} ^ (check_q[127] ? 128'h87 : 128'd0) ^ check_data;
    end
    strip_store source (
        .motion_enable(motion_enable && !key),.src_valid,.src_ready,.src_row,
        .clk,.reset(lane_reset),.blocks,
        .pixel_valid(state==INPUT_FRAME && host_valid && is_sample),
        .pixel_ready,.pixel_plane,.pixel_x({3'd0,word_index}),.pixel_y(blk[10:0]),.pixel_data(host_data),
        .invalid,.complete,.block_x,.block_y,.block_available(available),.release_strip(1'b0),
        .start,.plane,.row_valid,.pixels);
    fpv_last lane (.aq_mode(id[43:40]),.rate_hint,.selected,
        .clk,.reset(lane_reset),.key,.coarse(1'b1),.sb_x_last,.sb_y_last,.step_q12,.budget,
        .rd_data,.rd_valid,.rd_ready,.wr_valid,.wr_data,.wr_ready,
        .pixels,.start,.row_valid,.plane,.block_x,.block_y,.available,
        .source_good(complete),.source_valid(state == DRAIN),
        .byte_ready(1'b1),.byte_valid,.byte_last,.byte_abort,.byte_data);

    // Only the entropy tile and metadata return to the host.
    // The encoder cannot finish while replacement bytes are pending.
    (* syn_ramstyle="block_ram" *) logic [7:0] tile [0:8191];
    logic [13:0] len,ptr;
    logic [7:0] octet;
    logic [63:0] word_out;
    always_ff @(posedge clk) begin
        if (byte_valid && !lane_reset) tile[len[12:0]] <= byte_data;
        if (state == FETCH) octet <= tile[ptr[12:0]];
    end
    always_comb begin
        out_valid = 0;
        out_data = 0;
        out_last = 0;
        out_key = key;
        case (state)
            SEND: begin out_valid = run; out_data = word_out; end
            CHECK_LO: begin out_valid = run; out_data = check_q[63:0]; end
            CHECK_HI: begin out_valid = run; out_data = check_q[127:64]; end
            FOOT_ID: begin out_valid = run; out_data = id; end
            FOOT_INFO: begin
                out_valid = run;
                out_data = {32'h43383030,8'd160,7'b0,key,2'b0,len};
                out_last = run;
            end
            default: ;
        endcase
        // A prefix never sees a sample, predictor, check or stale tile word.
        // The true payload requires a validated full input and a drained lane.
        if (prefix_active || !frame_ok || !run) begin
            out_data = 64'd0;
            out_valid = run && first_ok && prefix_active;
            out_last = 0;
            out_key = 0;
        end
    end
    always_ff @(posedge clk) begin
        if (reset || fault) begin
            state <= IDLE;
            coding <= 0;
            have_last <= 0;
            key <= 1;
            bad <= fault && !reset;
            checks_ok <= 0;
        end else if (ddr_fault || (!port_release[1] && (state != IDLE || have_last))) begin
            bad <= 1; coding <= 0; have_last <= 0;
        end else if (!bad) begin
            if (frame_ready && frame_valid) begin
                state <= INPUT_FRAME;
                total <= 0;
                blk <= 0;
                len <= 0;
                id <= frame_id;
                key <= frame_id[61];
                word_index <= 0;
                coding <= 1;
                have_last <= 0;
                if (frame_mode != 0 || capture_ticks != 0 || frame_id[63:62] != 0 ||
                    (!frame_id[61] && (!have_last || last_size != frame_id[56]))) bad <= 1;
                case (frame_id[60:56])
                    5'd0: begin sb_x_last<=5'd9; sb_y_last<=5'd5; blocks<=13'd960; budget<=16'd3269; step_q12<=16'd13372; end
                    5'd1: begin sb_x_last<=5'd13; sb_y_last<=5'd7; blocks<=13'd1792; budget<=16'd3269; step_q12<=16'd7163; end
                    5'd8: begin sb_x_last<=5'd9; sb_y_last<=5'd5; blocks<=13'd960; budget<=16'd4102; step_q12<=16'd16926; end
                    5'd9: begin sb_x_last<=5'd13; sb_y_last<=5'd7; blocks<=13'd1792; budget<=16'd4102; step_q12<=16'd9067; end
                    5'd16: begin sb_x_last<=5'd9; sb_y_last<=5'd5; blocks<=13'd960; budget<=16'd4936; step_q12<=16'd20484; end
                    5'd17: begin sb_x_last<=5'd13; sb_y_last<=5'd7; blocks<=13'd1792; budget<=16'd4936; step_q12<=16'd10974; end
                    5'd24: begin sb_x_last<=5'd9; sb_y_last<=5'd5; blocks<=13'd960; budget<=16'd6602; step_q12<=16'd27593; end
                    5'd25: begin sb_x_last<=5'd13; sb_y_last<=5'd7; blocks<=13'd1792; budget<=16'd6602; step_q12<=16'd14782; end
                    default: bad <= 1;
                endcase
            end
            if (accept) begin
                total <= total + 1'b1;
                if (host_last != (total == 20'd783359)) bad <= 1;
                if (state == INPUT_FRAME) begin
                    if (!is_sample && host_data != 32'h80808080) bad <= 1;
                    if (word_index == end_of_record) begin
                        word_index <= 0;
                        blk <= blk + 1'b1;
                        if (blk + 1'b1 == blocks) state <= PADDING;
                    end else word_index <= word_index + 1'b1;
                end else begin
                    if (host_data != 32'h80808080) bad <= 1;
                    if (host_last) state <= DRAIN;
                end
            end
            if (!lane_reset) begin
                if (invalid || (byte_valid && (byte_abort || len >= 8192))) bad <= 1;
                if (byte_valid) begin
                    len <= len + 1'b1;
                    if (byte_last) begin
                        if (state != DRAIN || !first_ok || !complete || total != 783360)
                            bad <= 1;
                        state <= WAIT_RAM; ptr <= 0; word_out <= 0; coding <= 0;
                    end
                end
            end
            case (state)
                // Entropy may finish before the last AXI write response.
                // Preserve the tile while readback and the prior-stream check finish.
                WAIT_RAM: if (drained) begin
                    checks_ok <= write_check == check_q && (key || pair_checks_ok);
                    state <= VALIDATE;
                end
                VALIDATE: begin
                    if (!checks_ok) bad <= 1;
                    else if (publish && commit_ready) state <= WAIT_ACK;
                end
                WAIT_ACK: if (commit_done) begin
                    state <= FETCH;
                end
                FETCH: state <= SHIFT_BYTE;
                SHIFT_BYTE: begin
                    word_out[8*ptr[2:0]+:8] <= octet;
                    ptr <= ptr + 1'b1;
                    state <= (&ptr[2:0] || ptr + 1'b1 == len) ? SEND : FETCH;
                end
                SEND: if (out_ready && frame_ok && !prefix_active) begin
                    state <= ptr == len ? CHECK_LO : FETCH;
                    word_out <= 0;
                end
                CHECK_LO: if (out_ready) state <= CHECK_HI;
                CHECK_HI: if (out_ready) state <= FOOT_ID;
                FOOT_ID: if (out_ready) state <= FOOT_INFO;
                FOOT_INFO: if (out_ready) begin
                    state <= IDLE;
                    have_last <= 1;
                    last_size <= id[56];
                end
                default: ;
            endcase
        end
    end
    always_ff @(posedge clk) begin
        if (reset || fault || bad || (out_valid && out_ready && out_last)) begin
            first_ok <= 0; frame_ok <= 0; prefix_left <= 0;
        end else if (frame_valid && frame_ready) begin
            first_ok <= 0; frame_ok <= 0; prefix_left <= prefix_words[15:0];
        end else begin
            // Descriptor errors, unsupported profiles, invalid reference
            // state and any prior malformed sample stop accept through run.
            if (accept && state == INPUT_FRAME && blk == 0 &&
                word_index == end_of_record && !host_last && !invalid &&
                (is_sample || host_data == 32'h80808080))
                first_ok <= 1;
            if (prefix_active && out_valid && out_ready) prefix_left <= prefix_left-1'b1;
            if (state == WAIT_ACK && commit_done && run)
                frame_ok <= 1;
        end
    end
`ifdef VERILATOR
    always_ff @(posedge clk) if (!reset && out_valid) begin
        if (!first_ok || !run) $fatal(1,"early offer");
        if (prefix_active && (out_data != 0 || out_key || out_last)) $fatal(1,"nonzero prefix");
        if (!prefix_active && !frame_ok) $fatal(1,"early tile");
    end
`endif
endmodule
