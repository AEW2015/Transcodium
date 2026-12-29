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
    (* async_reg="true", syn_preserve=1 *) logic [1:0] encoder_reset;
    logic [1:0] error_sync;
    logic camera_fault;
    wire fifo_reset_n = reset_n && ddr_reset_n && !clear && !camera_abort && !camera_fault;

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
    result_cdc #(.WIDTH(65), .ADDRESS_BITS(5)) results (
        .reset_n(fifo_reset_n), .source_clk(codec_clk), .source_valid(result_valid),
        .source_data({result_last,result_data}), .source_ready(result_ready),
        .sink_clk(cam_clk), .sink_ready(tail_ready), .sink_valid(tail_valid),
        .sink_data({tail_last,tail_data})
    );
    always_ff @(posedge codec_clk or negedge fifo_reset_n)
        if (!fifo_reset_n) encoder_reset <= 0;
        else encoder_reset <= {encoder_reset[0],1'b1};

    assign pilot_valid = 0;
    assign pilot_data = 0;
    // H ties axi_clk and codec_clk to the same PLL net.
    av2_job job (
        .clk(codec_clk), .reset(!encoder_reset[1]),
        .start(desc_valid), .available(desc_take), .id(desc[127:64]),
        .pix_valid,.pix_last,.pix_ready,.pix_data,
        .result_valid,.result_last,.result_ready,.result_data,
        .error(ingress_error),.ddr_reset_n(encoder_reset[1]),.ddr_trained,.ddr_fault,.ddr_snapshot,
        .axi_awid,.axi_arid,.axi_awqos,.axi_arqos,.axi_awaddr,.axi_araddr,.axi_awlen,.axi_arlen,.axi_awsize,.axi_arsize,.axi_awburst,.axi_arburst,.axi_awvalid,.axi_arvalid,.axi_wvalid,.axi_wlast,.axi_awready,.axi_arready,.axi_wready,.axi_wdata,.axi_wstrb,.axi_rid,.axi_bid,.axi_rresp,.axi_bresp,.axi_rdata,.axi_rvalid,.axi_rlast,.axi_bvalid,.axi_rready,.axi_bready
    );
    (* async_reg = "true", syn_preserve = 1 *) logic error_meta, error_flag;
    always_ff @(posedge cam_clk) begin
        if (!reset_n || clear || camera_abort) begin
            error_meta <= 0;
            error_flag <= 0;
            error_sync <= 0;
        end else begin
            error_meta <= ingress_error;
            error_flag <= error_meta;
            error_sync <= {error_sync[0],error_flag};
        end
    end
    assign fault = camera_fault || camera_abort || error_sync[1];
    wire take = out_valid && out_ready;
    (* syn_preserve=1 *) logic final13, guard13;
    // Match count's reset, stall and take priority. Predecode the
    // last eligible payload word and the last padding word.
    always_ff @(posedge cam_clk)begin
        if(!reset_n || clear || camera_abort)begin
            final13<=0;
            guard13<=0;
        end else if(take)begin
            final13<=count==ENVELOPE_WORDS-2;
            guard13<=count==ENVELOPE_WORDS-6;
        end else if(camera_begin)begin
            final13<=0;
            guard13<=0;
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge cam_clk)if(reset_n && busy && !clear && !camera_abort)begin
        assert(final13==(count==ENVELOPE_WORDS-1));
        assert(guard13==(count==ENVELOPE_WORDS-5));
    end
`endif
    // The lower DWORD is already accepted when high_word is set.
    // The last upper DWORD clears it before the envelope begins padding.
    assign tail_ready = busy && !fault && !payload_end && out_ready && high_word;
    always_comb begin
        out_valid = busy && !fault && (payload_end || tail_valid);
        out_last = out_valid && final13;
        if (!payload_end) out_data = high_word ? tail_data[63:32] : tail_data[31:0];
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
                    if (high_word && tail_last) begin
                        payload_words <= count + 1'b1;
                        payload_end <= 1;
                    end
                    if (guard13 && !(high_word && tail_last)) begin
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

