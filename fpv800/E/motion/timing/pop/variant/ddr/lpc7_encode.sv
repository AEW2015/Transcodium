`timescale 1ns/1ps
// Convert one playback frame into a fixed-size LPC7 result envelope.
module lpc7_encode (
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
    input logic cam_clk, codec_clk, reset_n,
    input logic camera_begin, camera_abort, clear,
    input logic [63:0] frame_id, capture_ticks,
    input logic camera_valid, camera_last,
    input logic [31:0] camera_data,
    output logic camera_ready,
    output logic busy, done, fault,
    output logic out_valid, out_last,
    output logic [31:0] out_data,
    output logic pilot_valid,
    output logic [72:0] pilot_data,
    input logic pilot_ready,
    input logic out_ready
);
    localparam logic [19:0] ENVELOPE_WORDS = 20'd131072;
    logic [19:0] count, payload_words;
    logic high_word, payload_end;
    logic desc_ready, desc_valid, desc_take, ingress_error;
    logic pix_valid, pix_ready, pix_last;
    logic [31:0] pix_data;
    logic [127:0] desc;
    logic result_valid, result_last, result_ready;
    logic [63:0] result_data;
    logic tail_valid, tail_last, tail_ready;
    logic [63:0] tail_data;
    logic [1:0] encoder_reset, error_sync;
    logic camera_fault;
    wire fifo_reset_n = reset_n && !clear && !camera_abort && !camera_fault;

    stream_cdc #(.WIDTH(128), .ADDRESS_BITS(2)) descriptor (
        .reset_n(fifo_reset_n), .source_clk(cam_clk),
        .source_valid(camera_begin), .source_data({frame_id,capture_ticks}),
        .source_ready(desc_ready), .sink_clk(codec_clk), .sink_ready(desc_take),
        .sink_valid(desc_valid), .sink_data(desc)
    );
    stream_cdc #(.WIDTH(33), .ADDRESS_BITS(10)) pixels (
        .reset_n(fifo_reset_n), .source_clk(cam_clk),
        .source_valid(camera_valid), .source_data({camera_last,camera_data}),
        .source_ready(camera_ready), .sink_clk(codec_clk), .sink_ready(pix_ready),
        .sink_valid(pix_valid), .sink_data({pix_last,pix_data})
    );
    wire session = desc_valid && desc_take;
    wire spill_error;
    wire mux_valid, mux_last, mux_ready;
    wire [63:0] mux_data;
    logic split_codec;
    always_ff @(posedge codec_clk)
        if (!encoder_reset[1]) split_codec <= 0;
        else if (session) split_codec <= desc[1];
    upper_banks upper_queue (
        .clk(codec_clk), .clear(!encoder_reset[1] || session), .split(split_codec),
        .in_valid(mux_valid), .in_last(mux_last), .in_ready(mux_ready), .in_data(mux_data),
        .out_valid(result_valid), .out_last(result_last), .out_ready(result_ready), .out_data(result_data)
    );
    result_cdc #(.WIDTH(65), .ADDRESS_BITS(5)) results (
        .reset_n(fifo_reset_n), .source_clk(codec_clk), .source_valid(result_valid),
        .source_data({result_last,result_data}), .source_ready(result_ready),
        .sink_clk(cam_clk), .sink_ready(tail_ready), .sink_valid(tail_valid),
        .sink_data({tail_last,tail_data})
    );
    always_ff @(posedge codec_clk or negedge fifo_reset_n)
        if (!fifo_reset_n) encoder_reset <= 0;
        else encoder_reset <= {encoder_reset[0],1'b1};
    logic pilot_in_valid, pilot_in_last, pilot_in_ready;
    logic [7:0] pilot_byte, pilot_q;
    wire input_certified;
    pilot_cdc pilot (
        .reset_n(fifo_reset_n), .source_clk(codec_clk), .sink_clk(cam_clk),
        .in_valid(pilot_in_valid), .in_last(pilot_in_last),
        .in_byte(pilot_byte), .in_q(pilot_q), .in_ready(pilot_in_ready),
        .input_certified(input_certified), .session, .spill_error,
        .out_valid(pilot_valid), .out_data(pilot_data), .out_ready(pilot_ready)
    );
    ingress_pair #(.WITH_CAMERA(0), .WITH_DDR(0)) encoders (
        .axi_clk,.ddr_reset_n,.ddr_trained,.ddr_fault,.ddr_snapshot,
        .axi_awid,.axi_arid,.axi_awqos,.axi_arqos,.axi_awaddr,.axi_araddr,.axi_awlen,.axi_arlen,.axi_awsize,.axi_arsize,.axi_awburst,.axi_arburst,.axi_awvalid,.axi_arvalid,.axi_wvalid,.axi_wlast,.axi_awready,.axi_arready,.axi_wready,.axi_wdata,.axi_wstrb,.axi_rid,.axi_bid,.axi_rresp,.axi_bresp,.axi_rdata,.axi_rvalid,.axi_rlast,.axi_bvalid,.axi_rready,.axi_bready,
        .clk(codec_clk), .reset(!encoder_reset[1]), .fault(1'b0),
        .frame_valid(desc_valid), .frame_ready(desc_take), .frame_mode(2'b00),
        .frame_id(desc[127:64]), .capture_ticks(desc[63:0]), .base_addr(32'b0),
        .host_valid(pix_valid), .host_last(pix_last), .host_ready(pix_ready), .host_data(pix_data),
        .camera_valid(1'b0), .camera_last(1'b0), .camera_ready(), .camera_data(64'b0),
        .queued_words(), .arvalid(), .arready(1'b0), .araddr(), .arlen(), .arsize(), .arburst(),
        .rvalid(1'b0), .rready(), .rdata(256'b0), .rresp(2'b0), .rlast(1'b0),
        .out_valid(mux_valid), .out_ready(mux_ready), .out_last(mux_last),
        .pilot_valid(pilot_in_valid), .pilot_last(pilot_in_last),
        .pilot_byte, .pilot_q, .pilot_ready(pilot_in_ready), .input_certified,
        .out_data(mux_data), .out_key(), .error(ingress_error)
    );

    (* async_reg = "true", syn_preserve = 1 *) logic error_meta, error_flag;
    always_ff @(posedge cam_clk) begin
        if (!reset_n || clear || camera_abort) begin
            error_meta <= 0;
            error_flag <= 0;
            error_sync <= 0;
        end else begin
            error_meta <= ingress_error || spill_error;
            error_flag <= error_meta;
            error_sync <= {error_sync[0],error_flag};
        end
    end
    assign fault = camera_fault || camera_abort || error_sync[1];
    wire take = out_valid && out_ready;
    // The low DWORD handshake saves the upper half locally and
    // schedules exactly one FIFO pop on the next DMA edge. Keep the
    // saved upper half through any downstream stalls on that edge.
    logic [31:0] saved_high;
    logic saved_last;
    always_ff @(posedge cam_clk) begin
        if (!reset_n || clear || camera_abort)
            tail_ready <= 0;
        else
            tail_ready <= take && !payload_end && !high_word;
        // Preload while low to keep output_ready off the 33 data enables.
        if (!high_word) begin
            saved_high <= tail_data[63:32];
            saved_last <= tail_last;
        end
    end
    always_comb begin
        out_valid = busy && !fault && (payload_end || (high_word ? fifo_reset_n : tail_valid));
        out_last = out_valid && count == ENVELOPE_WORDS - 1'b1;
        if (!payload_end) out_data = high_word ? saved_high : tail_data[31:0];
        else case (count)
            ENVELOPE_WORDS-4: out_data = 32'h37525043;
            ENVELOPE_WORDS-3: out_data = {10'b0,payload_words,2'b00};
            default: out_data = 0;
        endcase
    end

    always_ff @(posedge cam_clk) begin
        if (!reset_n || clear || camera_abort) begin
            busy <= 0;
            done <= 0;
            count <= 0;
            payload_words <= 0;
            payload_end <= 0;
            high_word <= 0;
            camera_fault <= 0;
        end else begin
            done <= 0;
            if (camera_begin) begin
                busy <= 1;
                count <= 0;
                payload_end <= 0;
                high_word <= 0;
                if (!desc_ready || busy) camera_fault <= 1;
            end
            if (busy && error_sync[1]) begin
                busy <= 0;
                camera_fault <= 1;
            end
            if (take) begin
                count <= count + 1'b1;
                if (!payload_end) begin
                    high_word <= !high_word;
                    if (high_word && saved_last) begin
                        payload_words <= count + 1'b1;
                        payload_end <= 1;
                    end
                    if (count == ENVELOPE_WORDS - 5 && !(high_word && saved_last)) begin
                        busy <= 0;
                        camera_fault <= 1;
                    end
                end
                if (out_last) begin
                    busy <= 0;
                    done <= 1;
                end
            end
        end
    end
endmodule

// Codec-domain ring with 8192 entries. One unregistered 32-bit port
// writes a complete word in two cycles. A pending write reserves its slot.
// Read the two halves on independent available cycles and publish together.
module upper_banks (
    input logic clk, clear, split,
    input logic in_valid, in_last, output logic in_ready,
    input logic [63:0] in_data,
    output logic out_valid, out_last, input logic out_ready,
    output logic [63:0] out_data
);
    typedef enum logic [1:0] {IDLE, WRITE_LOW, WRITE_HIGH} wr_t;
    typedef enum logic [1:0] {WAIT_LOW, GET_LOW, WAIT_HIGH, GET_HIGH} rd_t;
    wr_t writer;
    rd_t reader;
    logic [13:0] head, tail, end_ptr;
    logic terminal, available, front_last;
    logic [63:0] pending, front;
    logic [31:0] ram_result;
    logic [12:0] write_address;
    wire full = tail == {~head[13],head[12:0]};
    wire empty = tail == head;
    wire bypass = empty && !available && out_ready;
    wire room = writer != WRITE_LOW && !full && !terminal;
    assign in_ready = split ? (!clear && (room || bypass)) : out_ready;
    assign out_valid = split ? (!clear && (available || (bypass && in_valid))) : in_valid;
    assign out_data = (!split || bypass) ? in_data : front;
    assign out_last = (!split || bypass) ? in_last : front_last;
    wire push = !clear && split && in_valid && !bypass && room;
    wire writing = writer != IDLE;
    wire can_fetch = !clear && !available && !writing && !empty;
    wire read_low = can_fetch && reader == WAIT_LOW;
    wire read_high = can_fetch && reader == WAIT_HIGH;
    wire [13:0] address = writing ? {write_address,writer==WRITE_HIGH} :
                                     {head[12:0],read_high};
    always_ff @(posedge clk) begin
        if (writer != WRITE_LOW) begin
            pending <= in_data;
            write_address <= tail[12:0];
        end
        if (clear) begin
            tail <= 0; head <= 0; terminal <= 0; end_ptr <= 0;
            writer <= IDLE; reader <= WAIT_LOW; available <= 0;
        end else begin
            if (push) begin
                tail <= tail + 1'b1;
                if (in_last) begin end_ptr <= tail; terminal <= 1; end
            end
            writer <= writer == WRITE_LOW ? WRITE_HIGH : push ? WRITE_LOW : IDLE;
            if (out_ready) available <= 0;
            case (reader)
                WAIT_LOW: if (read_low) reader <= GET_LOW;
                GET_LOW: begin
                    front[31:0] <= ram_result;
                    reader <= WAIT_HIGH;
                end
                WAIT_HIGH: if (read_high) reader <= GET_HIGH;
                GET_HIGH: begin
                    front[63:32] <= ram_result;
                    front_last <= terminal && head == end_ptr;
                    available <= 1;
                    head <= head + 1'b1;
                    reader <= WAIT_LOW;
                end
            endcase
        end
    end
    SP512K #(.OUTREG("NO_REG"),.GSR("DISABLED"),.ECC_BYTE_SEL("BYTE_EN")) storage (
        .CLK(clk), .AD(address), .CS(1'b1), .CE(writing || read_low || read_high), .WE(writing),
        .DI(writer==WRITE_HIGH ? pending[63:32] : pending[31:0]), .DO(ram_result),
        .BYTEEN_N(4'b0), .RSTOUT(1'b0), .CEOUT(1'b1), .ERRDECA(), .ERRDECB()
    );
endmodule
