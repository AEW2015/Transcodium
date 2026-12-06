// Native GTS PF0 BAR0 diagnostic. Only host memory requests are accepted;
// all TX packets are read completions. Bus mastering is unnecessary.
module gts_codec_application #(
    parameter bit TWO_CTU_ROWS=0,
    parameter bit UHD_PROFILE=0,
    parameter bit EXTERNAL_CODEC=0,
    parameter bit DMA_EXTENSION=0,
    parameter bit PACKED_EGRESS=0,
    parameter bit STAGED_CODEC=0
) (
    input wire clk, rst, cfg_clk, cfg_rst, link_up,
    input wire shadow_valid, input wire [39:0] shadow_data,
    input wire credit_valid, input wire [18:0] credit_data,
    input wire [127:0] rx_data,input wire [15:0] rx_keep,input wire rx_valid,rx_last,
    output wire rx_ready,output logic [127:0] tx_data,output wire [15:0] tx_keep,
    output wire tx_valid,tx_last,input wire tx_ready,
    output logic busy,done,bad_data,bad_tlp,
    // The optional backend shares cfg_clk. A link reset flushes its session
    // without resetting the external memory controller or clock crossing.
    output wire codec_flush, codec_s_valid, codec_s_last,
    output wire [7:0] codec_s_data,
    input wire codec_s_ready,
    input wire codec_byte_valid, codec_byte_last,
    input wire [7:0] codec_byte_data,
    output wire codec_byte_ready,
    input wire codec_done_valid,
    output wire codec_done_ready,
    input wire [7:0] codec_done_status,
    output wire [3:0] codec_stats_index,
    input wire [31:0] codec_stats_value,
    output logic pci_master_enabled,
    input wire dma_blocks_codec,
    output wire codec_idle,
    output wire dma_register_write,
    output wire [4:0] dma_register_index,
    output wire [31:0] dma_register_write_data,
    input wire [31:0] dma_register_read_data
);
    wire [127:0] buffered;
    wire [15:0] keep;
    wire valid, last, consume, synced_shadow_valid;
    wire [39:0] synced_shadow_data;
    gts_shadow_bridge u_shadow (
        .src_clk(cfg_clk),.src_rst(cfg_rst),.shadow_valid,.shadow_data,.dst_clk(clk),.dst_rst(rst),
        .out_valid(synced_shadow_valid),.out_data(synced_shadow_data));
    gts_axis_rx_buffer u_rx_buffer (
        .clk,.rst,.in_data(rx_data),.in_keep(rx_keep),.in_last(rx_last),.in_valid(rx_valid),.in_ready(rx_ready),
        .out_data(buffered),.out_keep(keep),.out_last(last),.out_valid(valid),.out_ready(consume));
    logic mse;
    always_ff @(posedge clk) begin
        if(rst) begin
            mse<=0;
            pci_master_enabled<=0;
        end
        // The bridge forwards PF0 MSE at bit 23 and BME at bit 20.
        else if(synced_shadow_valid) begin
            mse<=synced_shadow_data[23];
            pci_master_enabled<=synced_shadow_data[20];
        end
    end

    logic [127:0] header, cpl_header;
    logic [31:0] cpl_word;
    logic has_data;
    typedef enum logic [2:0] {HEADER,META,WRITE_DATA,DROP,TX_WAIT,TX_HEADER,TX_META,TX_DATA} phase_t;
    phase_t phase;
    wire read_tlp=header[31:24]==8'h00 || header[31:24]==8'h20;
    wire write_tlp=header[31:24]==8'h40 || header[31:24]==8'h60;
    wire message_tlp=(header[31:24]&8'hb8)==8'h30;
    wire [11:0] address=header[29]?{header[107:98],2'b0}:{header[75:66],2'b0};
    wire meta_ok=keep==16'hffff && !buffered[46] && buffered[34:32]==0 && !buffered[29] &&
                 buffered[50:47]==0 && header[15:12]==0 && header[22:20]==0 && !header[18];
    wire access_ok=meta_ok && header[9:0]==1 && header[39:32]==8'h0f && mse && link_up;
    wire [7:0] request_tag=header[47:40];
    wire legal_read=phase==META && valid && read_tlp && access_ok && last;
    wire legal_write=phase==WRITE_DATA && valid && keep==16'h000f && last;
    wire dma_address=DMA_EXTENSION && address[11:7]==5'h02;
    assign dma_register_write=legal_write && dma_address;
    assign dma_register_index=address[6:2];
    assign dma_register_write_data=buffered[31:0];
    assign consume=!rst && (phase==HEADER || phase==META || phase==WRITE_DATA || phase==DROP);

    logic close_ingress;
    logic [31:0] seq,pts_lo,pts_hi,session,ingress_count,egress_count,completion_count;
    wire host_active,codec_active,mailbox_ready,have_event,core_ready,core_valid;
    wire [33:0] ingress_packet;
    wire [8:0] core_input;
    localparam int COMPLETION_BITS=PACKED_EGRESS ? 36 : 10;
    wire [COMPLETION_BITS-1:0] host_packet, codec_event;
    wire [9:0] host_event;
    wire [31:0] packed_word;
    wire [2:0] packed_count;
    wire packed_last, packed_terminal;
    logic [1:0] word_lane;
    wire accept_byte=mailbox_ready && !close_ingress && host_active && (!DMA_EXTENSION || !dma_blocks_codec);
    assign codec_idle=host_active && !busy && !have_event;
    wire write_word=address==12'h030;
    wire ingress_write=legal_write && (address==12'h008 || write_word);
    wire issue_byte=ingress_write && accept_byte;
    wire packet_word=ingress_packet[33];
    wire packet_last=ingress_packet[32];
    wire packet_ready=core_ready && (!packet_word || word_lane==2'd3);
    assign core_input={packet_last,ingress_packet[8*word_lane+:8]};
    always_ff @(posedge cfg_clk) begin
        if (!codec_active) word_lane<=0;
        else if (core_valid && core_ready && packet_word) word_lane<=word_lane+1'b1;
    end
    wire event_done=host_event[9];
    wire have_word=PACKED_EGRESS && have_event && !event_done;
    wire read_event=legal_read && address==12'h00c && have_event;
    wire read_word=legal_read && address==12'h040 && have_word;
    wire retire_event;
    wire stats_ready, stats_valid, soft_flush;
    wire [31:0] stats_data;
    logic [31:0] register_data;
    always_comb begin
        case(address)
            12'h000: register_data=32'h35435648; // HVC5, little-endian
            12'h004: register_data={19'b0,packed_terminal,packed_last,packed_count,1'b0,
                                    bad_tlp,bad_data,done,busy,host_active,have_event,accept_byte};
            12'h00c: register_data=have_event ? {1'b1,21'b0,host_event} : 0;
            12'h010: register_data=ingress_count;
            12'h014: register_data=egress_count;
            12'h018: register_data=completion_count;
            12'h01c: register_data={8'd1,8'b0,STAGED_CODEC,PACKED_EGRESS,DMA_EXTENSION,EXTERNAL_CODEC,EXTERNAL_CODEC,
                                    1'b1,UHD_PROFILE,TWO_CTU_ROWS,8'h01};
            12'h020: register_data=seq;
            12'h024: register_data=pts_lo;
            12'h028: register_data=pts_hi;
            12'h02c: register_data=session;
            12'h034: register_data={30'b0,stats_valid,stats_ready};
            12'h038: register_data=stats_valid ? stats_data : 0;
            12'h03c: register_data={31'b0,soft_flush};
            12'h040: register_data=have_word ? packed_word : 0;
            default: register_data=dma_address ? dma_register_read_data : 0;
        endcase
    end

    wire enc_valid,enc_ready,enc_last,terminal_valid,terminal_ready;
    wire [7:0] enc_byte,codec_status;
    wire event_valid,event_ready;
    if(PACKED_EGRESS) begin : packed_egress
        logic [1:0] lane;
        wire last_lane=lane==host_packet[33:32];
        assign packed_terminal=have_event && host_packet[35];
        assign packed_last=have_event && !host_packet[35] && host_packet[34];
        assign packed_count=have_event && !host_packet[35] ?
                            {1'b0,host_packet[33:32]}+3'd1-{1'b0,lane} : 3'd0;
        assign packed_word=host_packet[31:0]>>(8*lane);
        assign host_event=host_packet[35] ? {2'b10,host_packet[7:0]} :
                          {1'b0,host_packet[34] && last_lane,packed_word[7:0]};
        assign retire_event=read_word || (read_event && (event_done || last_lane));
        always_ff @(posedge clk) begin
            if(!host_active || retire_event) lane<=0;
            else if(read_event) lane<=lane+1'b1;
        end

        gts_codec_egress_words pack (
            .clk(cfg_clk),.active(codec_active),.enc_valid,.enc_ready,.enc_last,.enc_byte,
            .terminal_valid,.terminal_ready,.codec_status,.event_valid,.event_ready,.event_data(codec_event)
        );
    end else begin : byte_egress
        assign packed_word=0;
        assign packed_count=0;
        assign packed_last=0;
        assign packed_terminal=0;
        assign host_event=host_packet;
        assign retire_event=read_event;
        assign enc_ready=event_ready && !terminal_valid;
        assign terminal_ready=event_ready;
        assign event_valid=terminal_valid || enc_valid;
        assign codec_event=terminal_valid ? {2'b10,codec_status} : {1'b0,enc_last,enc_byte};
    end
    packet_cdc #(.CMD_BITS(34),.COMPLETION_BITS(COMPLETION_BITS)) bytes (
        .host_clk(clk),.codec_clk(cfg_clk),.flush_async(rst || cfg_rst || !link_up || soft_flush),
        .host_active,.codec_active,
        .host_submit_valid(issue_byte),.host_submit_ready(mailbox_ready),
        .host_submit_data({write_word,!write_word && buffered[8],buffered[31:0]}),
        .codec_submit_valid(core_valid),.codec_submit_ready(packet_ready),.codec_submit_data(ingress_packet),
        .codec_done_valid(event_valid),.codec_done_ready(event_ready),.codec_done_data(codec_event),
        .host_done_valid(have_event),.host_done_ready(retire_event),.host_done_data(host_packet)
    );
    assign codec_flush=!codec_active;
    assign codec_s_valid=EXTERNAL_CODEC && core_valid;
    assign codec_s_last=core_input[8];
    assign codec_s_data=core_input[7:0];
    assign codec_byte_ready=EXTERNAL_CODEC && enc_ready;
    assign codec_done_ready=EXTERNAL_CODEC && terminal_ready;
    generate if (EXTERNAL_CODEC) begin : external_backend
        logic [5:0] reset_hold;
        logic stats_pending;
        logic [31:0] stats_snapshot;
        wire stats_command_valid, stats_reply_ready;
        wire take_stats=stats_command_valid && !stats_pending;
        assign soft_flush=|reset_hold;
        always_ff @(posedge clk) begin
            if (rst || !link_up) reset_hold<=0;
            else if (legal_write && address==12'h03c && buffered[31:0]==32'h53455353)
                reset_hold<=6'd63;
            else if (soft_flush) reset_hold<=reset_hold-1'b1;
        end
        always_ff @(posedge cfg_clk) begin
            if (!codec_active) stats_pending<=0;
            else if (take_stats) begin
                stats_snapshot<=codec_stats_value;
                stats_pending<=1;
            end else if (stats_reply_ready) stats_pending<=0;
        end
        packet_cdc #(.CMD_BITS(4),.COMPLETION_BITS(32)) diagnostic (
            .host_clk(clk),.codec_clk(cfg_clk),.flush_async(rst || cfg_rst || !link_up || soft_flush),
            .host_active(),.codec_active(),
            .host_submit_valid(legal_write && address==12'h034 && buffered[31:4]==0 && stats_ready),
            .host_submit_ready(stats_ready),.host_submit_data(buffered[3:0]),
            .codec_submit_valid(stats_command_valid),.codec_submit_ready(take_stats),
            .codec_submit_data(codec_stats_index),.codec_done_valid(stats_pending),
            .codec_done_ready(stats_reply_ready),.codec_done_data(stats_snapshot),
            .host_done_valid(stats_valid),.host_done_ready(legal_read && address==12'h038),
            .host_done_data(stats_data)
        );
        assign core_ready=codec_s_ready;
        assign enc_valid=codec_byte_valid;
        assign enc_last=codec_byte_last;
        assign enc_byte=codec_byte_data;
        assign terminal_valid=codec_done_valid;
        assign codec_status=codec_done_status;
    end else begin : inline_backend
        assign codec_stats_index=0;
        assign stats_ready=0;
        assign stats_valid=0;
        assign stats_data=0;
        assign soft_flush=0;
    if (UHD_PROFILE) begin : native_uhd
        uhd_transcode codec (
            .clk(cfg_clk),.rst(!codec_active),.s_valid(core_valid),.s_last(core_input[8]),
            .s_data(core_input[7:0]),.s_ready(core_ready),.byte_valid(enc_valid),.byte_last(enc_last),
            .byte_ready(enc_ready),.byte_data(enc_byte),.done_valid(terminal_valid),
            .done_ready(terminal_ready),.status(codec_status),.recon_sb('0),.recon_y(),.recon_u(),.recon_v(),
            .decoded_fire(),.scaled_fire(),.decoded_addr(),.decoded_pixels(),.scaled_pixel(),
            .external_ref_sample('0),.external_ref_valid(1'b0),.external_write_ready(1'b0),
            .external_ref_ready(),.external_write_valid(),.external_ref_addr());
    end else begin : tiny
    ctu_transcode #(.TWO_CTU_ROWS(TWO_CTU_ROWS)) codec (
        .clk(cfg_clk),.rst(!codec_active),.s_valid(core_valid),.s_last(core_input[8]),
        .s_data(core_input[7:0]),.s_ready(core_ready),.byte_valid(enc_valid),.byte_last(enc_last),
        .byte_ready(enc_ready),.byte_data(enc_byte),.done_valid(terminal_valid),
        .done_ready(terminal_ready),.status(codec_status),.recon_y(),.recon_u(),.recon_v(),
        .verified_pixel_valid(),.verified_pixel_addr(),.verified_pixel_data());
    end end endgenerate

    always_ff @(posedge clk) begin
        if(!host_active) begin
            busy<=0; done<=0; bad_data<=0; close_ingress<=0;
            seq<=0; pts_lo<=0; pts_hi<=0; session<=0;
            ingress_count<=0; egress_count<=0; completion_count<=0;
        end else begin
            if(issue_byte) begin
                busy<=1; done<=0; ingress_count<=ingress_count+(write_word ? 32'd4 : 32'd1);
                if(!write_word && buffered[8]) close_ingress<=1;
            end else if(ingress_write) bad_data<=1;
            if(legal_write && !busy) begin
                case(address)
                    12'h020: seq<=buffered[31:0];
                    12'h024: pts_lo<=buffered[31:0];
                    12'h028: pts_hi<=buffered[31:0];
                    12'h02c: session<=buffered[31:0];
                    default: ;
                endcase
            end
            if(read_event || read_word) begin
                if(event_done) begin
                    busy<=0; done<=1; close_ingress<=0; completion_count<=completion_count+1'b1;
                end else egress_count<=egress_count+(read_word ? 32'(packed_count) : 32'd1);
            end
        end
    end

    wire completion_credit;
    wire take_credit=phase==TX_HEADER && tx_ready;
    gts_tx_credits credits(.clk,.rst,.update_valid(credit_valid),.update_data(credit_data),.take(take_credit),
        .kind(2'd2),.data_units({6'b0,has_data}),.write_ok(),.read_ok(),.completion_ok(completion_credit),.write_units(7'd0));
    assign tx_valid=!rst && (phase==TX_HEADER || phase==TX_META || phase==TX_DATA);
    assign tx_last=(phase==TX_META && !has_data) || phase==TX_DATA;
    assign tx_keep=phase==TX_DATA ? 16'h000f : 16'hffff;
    always_comb begin
        case(phase)
            TX_HEADER: tx_data=cpl_header;
            TX_DATA: tx_data={96'd0,cpl_word};
            default: tx_data=0;
        endcase
    end
    logic delayed_completion;
    always_ff @(posedge clk) begin
        if(rst) begin phase<=HEADER; bad_tlp<=0; delayed_completion<=0; end
        else case(phase)
            HEADER: if(valid) begin
                delayed_completion<=0;
                if(keep!=16'hffff || last) begin
                    bad_tlp<=1; phase<=last ? HEADER : DROP;
                end else begin header<=buffered; phase<=META; end
            end
            META: if(valid) begin
                if(read_tlp) begin
                    has_data<=legal_read;
                    cpl_word<=register_data;
                    cpl_header<=0;
                    cpl_header[31:0]<=legal_read ? 32'h4a000001 : 32'h0a000000;
                    cpl_header[23]<=header[23]; cpl_header[19]<=header[19];
                    cpl_header[63:32]<=legal_read ? 32'd4 : 32'h00002000;
                    cpl_header[95:64]<={header[63:48],request_tag,1'b0,address[6:0]};
                    delayed_completion<=!last;
                    phase<=last ? TX_WAIT : DROP;
                end else if(write_tlp && access_ok && !last) phase<=WRITE_DATA;
                else begin
                    if(!message_tlp) bad_tlp<=1;
                    phase<=last ? HEADER : DROP;
                end
            end
            WRITE_DATA: if(valid) begin
                if(!legal_write) bad_tlp<=1;
                phase<=last ? HEADER : DROP;
            end
            DROP: if(valid && last) phase<=delayed_completion ? TX_WAIT : HEADER;
            TX_WAIT: if(completion_credit) phase<=TX_HEADER;
            TX_HEADER: if(tx_ready) phase<=TX_META;
            TX_META: if(tx_ready) phase<=has_data ? TX_DATA : HEADER;
            TX_DATA: if(tx_ready) phase<=HEADER;
            default: phase<=HEADER;
        endcase
    end
endmodule

// The count is the last occupied lane of a complete word and the number of
// accumulated bytes while building one. Publishing the word locks its data
// until the existing held mailbox captures it.
module gts_codec_egress_words (
    input wire clk, active, enc_valid, enc_last,
    input wire [7:0] enc_byte,
    output wire enc_ready,
    input wire terminal_valid,
    input wire [7:0] codec_status,
    output wire terminal_ready,
    output wire event_valid,
    input wire event_ready,
    output wire [35:0] event_data
);
    logic [31:0] payload;
    logic [1:0] count;
    logic word_valid, word_last;
    wire send_terminal=terminal_valid && count==0 && !word_valid;
    assign enc_ready=active && !word_valid && !terminal_valid;
    assign terminal_ready=active && event_ready && send_terminal;
    assign event_valid=active && (word_valid || send_terminal);
    assign event_data=word_valid ? {1'b0,word_last,count,payload} : {4'b1000,24'b0,codec_status};

    always_ff @(posedge clk) begin
        if(!active || (word_valid && event_ready)) begin
            payload<=0;
            count<=0;
            word_valid<=0;
            word_last<=0;
        end else if(enc_valid && enc_ready) begin
            payload[8*count+:8]<=enc_byte;
            if(enc_last || count==3) begin
                word_valid<=1;
                word_last<=enc_last;
            end else count<=count+1'b1;
        end else if(terminal_valid && !word_valid && count!=0) begin
            // Forward any data the codec already produced before its error.
            // The host can still detect a malformed or unterminated stream.
            count<=count-1'b1;
            word_valid<=1;
            word_last<=0;
        end
    end
endmodule
