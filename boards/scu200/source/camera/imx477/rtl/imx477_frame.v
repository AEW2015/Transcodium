module imx477_frame(
    input wire ref200, mipi_clk_p, mipi_clk_n,
    input wire [1:0] mipi_data_p, mipi_data_n,
    input wire clk, reset, arm, pop,
    input wire av1_arm, av1_pop, force_key,
    input wire [1:0] quality,
    output wire [255:0] av1_data,
    output wire av1_available, av1_fault,
    output wire [31:0] av1_bytes,
    input wire [23:0] white_balance,
    output wire [255:0] data,
    output wire available,
    output reg fault=0,
    output reg [31:0] frames=0, lines=0, missed=0, rejected=0
);
    localparam PAIRS_PER_LINE = 960;
    localparam FRAME_WORDS = 1036800;
    localparam DMA_WORDS = 1037312;
    localparam TIMEOUT_CYCLES = 25000000;

    wire word_valid, word_sof, word_eol, input_loss, config_failed;
    wire [31:0] word_data;
    imx477_video video (
        .ref200(ref200), .mipi_clk_p(mipi_clk_p), .mipi_clk_n(mipi_clk_n),
        .mipi_data_p(mipi_data_p), .mipi_data_n(mipi_data_n), .clk(clk), .reset(reset),
        .white_balance(white_balance), .word_valid(word_valid), .word_sof(word_sof),
        .word_eol(word_eol), .word_data(word_data), .input_loss(input_loss),
        .config_failed(config_failed)
    );

    camera_av1_dma compressed(
        .clk(clk), .reset(reset), .arm(av1_arm), .pop(av1_pop),
        .word_valid(word_valid), .word_sof(word_sof), .word_eol(word_eol),
        .input_loss(input_loss), .word_data(word_data), .quality(quality), .force_key(force_key),
        .data(av1_data), .available(av1_available), .fault(av1_fault), .byte_count(av1_bytes)
    );

    reg arm_previous=0, started=0, padding=0;
    reg [20:0] words=0;
    reg [9:0] column=0;
    reg [24:0] timer=0;
    reg [223:0] pack=0;
    wire fifo_full, fifo_empty, fifo_wr_reset_busy, fifo_rd_reset_busy;
    wire live_word = word_valid && (started || word_sof) && !padding;
    wire allow_word = arm && arm_previous && words<DMA_WORDS &&
                      !fifo_full && !fifo_wr_reset_busy;
    wire take = allow_word && (live_word || padding);
    wire push = take && words[2:0]==7;
    wire [31:0] next_word = padding ? 32'h80108010 : word_data;

    assign available = !fifo_empty && !fifo_rd_reset_busy;
    xpm_fifo_sync #(
        .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(4096),
        .WRITE_DATA_WIDTH(256), .READ_DATA_WIDTH(256),
        .READ_MODE("fwft"), .FIFO_READ_LATENCY(0), .USE_ADV_FEATURES("0000")
    ) payload_fifo (
        .wr_clk(clk), .rst(reset), .din({next_word,pack}), .wr_en(push),
        .full(fifo_full), .wr_rst_busy(fifo_wr_reset_busy),
        .dout(data), .rd_en(pop), .empty(fifo_empty), .rd_rst_busy(fifo_rd_reset_busy),
        .sleep(1'b0), .injectsbiterr(1'b0), .injectdbiterr(1'b0)
    );

    always @(posedge clk) begin
        arm_previous<=arm;
        if (word_valid && word_eol) lines<=lines+1'b1;
        if (word_valid && word_sof) begin
            frames<=frames+1'b1;
            if (!arm || started || !arm_previous) missed<=missed+1'b1;
        end
        if (reset || !arm || !arm_previous) begin
            started<=0;
            padding<=0;
            words<=0;
            column<=0;
            timer<=0;
            fault<=0;
        end else if (words<DMA_WORDS) begin
            if (timer<TIMEOUT_CYCLES) timer<=timer+1'b1;
            if (!padding &&
                (timer==TIMEOUT_CYCLES || config_failed ||
                 (live_word && (fifo_full || fifo_wr_reset_busy || input_loss ||
                   (started && word_sof) || word_eol!=(column==PAIRS_PER_LINE-1))))) begin
                fault<=1;
                padding<=1;
                rejected<=rejected+1'b1;
            end
            if (take) begin
                pack<={next_word,pack[223:32]};
                words<=words+1'b1;
                if (live_word) begin
                    started<=1;
                    column<=word_eol ? 10'd0 : column+1'b1;
                end
                if (words==FRAME_WORDS-1) padding<=1;
            end
        end
    end
endmodule

// Shared CSI-2, crop, debayer and color pipeline.
module imx477_video(
    input wire ref200, mipi_clk_p, mipi_clk_n,
    input wire [1:0] mipi_data_p, mipi_data_n,
    input wire clk, reset,
    input wire [23:0] white_balance,
    output wire word_valid, word_sof, word_eol,
    output wire [31:0] word_data,
    output reg input_loss, config_failed,
    output wire [7:0] video_status,
    output wire [63:0] word_frame_id, word_capture_ticks,
    output wire word_metadata_valid
);
    wire [23:0] raw;
    wire [71:0] rgb;
    wire raw_sof, raw_eol, raw_valid, rgb_sof, rgb_eol, rgb_valid;
    wire rgb_input_ready;
    wire configured;
    reg [9:0] sensor_pair=0;
    wire [9:0] pair_number = raw_sof ? 10'd0 : sensor_pair;
    wire retain_pair = pair_number>=27 && pair_number<987;
    wire crop_sof = pair_number==27;
    wire crop_eol = pair_number==986;
    reg first_line=0, frame_configured=0;
    wire forward_pair = retain_pair && frame_configured;
    // The CSI video port can pause its buffered output during debayer stalls.
    // Discard the side crop without stalling and advance only on a transfer.
    wire raw_ready = !forward_pair || rgb_input_ready;
    initial input_loss=0;

    // Count CSI frame starts before request admission. Queue metadata at
    // the ISP ingress and pop it at the corresponding color-output SOF.
    reg [63:0] video_ticks=0, sensor_frame_id=0, capture_ticks=0;
    reg [127:0] isp_metadata [0:3];
    reg [1:0] metadata_write=0, metadata_read=0;
    reg [2:0] metadata_count=0;
    reg metadata_error=0;
    wire queue_metadata = raw_valid && raw_ready && forward_pair && first_line && crop_sof;
    wire pop_metadata = word_valid && word_sof && metadata_count!=0;
    wire push_metadata = queue_metadata && (metadata_count<4 || pop_metadata);
    assign {word_frame_id,word_capture_ticks} = isp_metadata[metadata_read];
    assign word_metadata_valid = metadata_count!=0 && !metadata_error;

    always @(posedge clk) begin
        if (reset) begin
            video_ticks<=0;
            sensor_frame_id<=0;
            capture_ticks<=0;
            metadata_write<=0;
            metadata_read<=0;
            metadata_count<=0;
            metadata_error<=0;
        end else begin
            video_ticks<=video_ticks+1'b1;
            if (raw_valid && raw_ready && raw_sof) begin
                sensor_frame_id<=sensor_frame_id+1'b1;
                capture_ticks<=video_ticks;
            end
            if (push_metadata) begin
                isp_metadata[metadata_write]<={sensor_frame_id,capture_ticks};
                metadata_write<=metadata_write+1'b1;
            end
            if (pop_metadata) metadata_read<=metadata_read+1'b1;
            case ({push_metadata,pop_metadata})
                2'b10: metadata_count<=metadata_count+1'b1;
                2'b01: metadata_count<=metadata_count-1'b1;
                default: ;
            endcase
            if ((queue_metadata && !push_metadata) || (word_valid && word_sof && !pop_metadata))
                metadata_error<=1;
        end
    end

    imx477_csi receiver(
        .dphy_clk_200M(ref200), .video_aclk(clk), .video_aresetn(!reset),
        .ctrl_core_en(1'b1), .active_lanes(2'd1),
        .mipi_phy_if_clk_p(mipi_clk_p), .mipi_phy_if_clk_n(mipi_clk_n),
        .mipi_phy_if_data_p(mipi_data_p), .mipi_phy_if_data_n(mipi_data_n),
        .video_out_tdata(raw), .video_out_tuser(raw_sof), .video_out_tlast(raw_eol),
        .video_out_tvalid(raw_valid), .video_out_tready(raw_ready)
    );

    always @(posedge clk) begin
        if (reset) begin
            sensor_pair<=0;
            first_line<=0;
            frame_configured<=0;
            input_loss<=0;
        end else if (raw_valid && raw_ready) begin
            sensor_pair<=raw_eol ? 10'd0 : pair_number+1'b1;
            if (raw_sof) begin
                first_line<=1;
                frame_configured<=configured;
                input_loss<=0;
            end
            if (raw_eol) first_line<=0;
            if (raw_eol!=(pair_number==1013)) input_loss<=1;
        end
    end

    function [11:0] subtract_black(input [11:0] sample);
        subtract_black = sample > 256 ? sample-12'd256 : 12'd0;
    endfunction

    initial config_failed=0;
    assign video_status = {config_failed, configured, input_loss, rgb_valid && rgb_eol,
                          rgb_valid && rgb_sof, rgb_valid, raw_valid && raw_sof, raw_valid};

`ifdef SCU200_COMPACT_DEMOSAIC
    assign configured = !reset;
    assign rgb_input_ready = 1'b1;
    imx477_compact_demosaic debayer(
        .clk(clk), .reset(reset),
        .raw({subtract_black(raw[23:12]),subtract_black(raw[11:0])}),
        .valid(raw_valid && forward_pair), .sof(first_line && crop_sof), .eol(crop_eol),
        .rgb(rgb), .rgb_valid(rgb_valid), .rgb_sof(rgb_sof), .rgb_eol(rgb_eol)
    );
`else
    // Program width, height, RGGB phase, and auto-restart through AXI-Lite.
    reg [2:0] setting=0;
    reg aw_sent=0, w_sent=0;
    wire aw_ready, w_ready, b_valid;
    wire [1:0] b_response;
    wire configuring=setting<4 && !config_failed;
    assign configured = setting==4 && !config_failed;
    wire [5:0] aw_address = setting==0 ? 6'h10 : setting==1 ? 6'h18 :
                            setting==2 ? 6'h28 : 6'h00;
    wire [31:0] w_data = setting==0 ? 1920 : setting==1 ? 1080 :
                         setting==2 ? 0 : 32'h81;
    always @(posedge clk) begin
        if (reset) begin
            setting<=0;
            aw_sent<=0;
            w_sent<=0;
            config_failed<=0;
        end else if (configuring) begin
            if (aw_ready) aw_sent<=1;
            if (w_ready) w_sent<=1;
            if (b_valid) begin
                setting<=setting+1'b1;
                aw_sent<=0;
                w_sent<=0;
                if (b_response!=0) config_failed<=1;
            end
        end
    end

    camera_demosaic debayer(
        .ap_clk(clk), .ap_rst_n(!reset),
        .s_axi_CTRL_AWADDR(aw_address), .s_axi_CTRL_AWVALID(configuring && !aw_sent),
        .s_axi_CTRL_AWREADY(aw_ready),
        .s_axi_CTRL_WDATA(w_data), .s_axi_CTRL_WSTRB(4'hf),
        .s_axi_CTRL_WVALID(configuring && !w_sent), .s_axi_CTRL_WREADY(w_ready),
        .s_axi_CTRL_BVALID(b_valid), .s_axi_CTRL_BREADY(1'b1), .s_axi_CTRL_BRESP(b_response),
        .s_axi_CTRL_ARADDR(6'd0), .s_axi_CTRL_ARVALID(1'b0), .s_axi_CTRL_RREADY(1'b1),
        .s_axis_video_TDATA({subtract_black(raw[23:12]),subtract_black(raw[11:0])}),
        .s_axis_video_TVALID(raw_valid && forward_pair),
        .s_axis_video_TREADY(rgb_input_ready),
        .s_axis_video_TKEEP(3'b111), .s_axis_video_TSTRB(3'b111),
        .s_axis_video_TID(1'b0), .s_axis_video_TDEST(1'b0),
        .s_axis_video_TUSER(first_line && crop_sof), .s_axis_video_TLAST(crop_eol),
        .m_axis_video_TDATA(rgb), .m_axis_video_TVALID(rgb_valid), .m_axis_video_TREADY(1'b1),
        .m_axis_video_TUSER(rgb_sof), .m_axis_video_TLAST(rgb_eol)
    );
`endif

    rgb_yuyv convert(
        .clk(clk), .valid(rgb_valid), .sof(rgb_sof), .eol(rgb_eol), .rgb(rgb),
        .white_balance(white_balance), .word_valid(word_valid),
        .word_sof(word_sof), .word_eol(word_eol), .word_data(word_data)
    );

endmodule
