// One Native GTS PF0 DMA requester. A packet arbiter supplies TX credits and
// routes the requester's completions here after classifying the first RX beat.
// A request is at most 16 bytes and never leaves one aligned 16-byte window.
module p4v2_gts_ddr_requester (
    input logic clk, rst, permitted, client_active,
    output logic requester_idle, quarantine_fault,
    input logic [15:0] requester_id,
    input logic posted_credit, nonposted_credit,
    output logic take_posted, take_nonposted,
    input logic host_rd_valid, output logic host_rd_ready,
    input logic [63:0] host_addr, input logic [4:0] host_bytes,
    output logic host_rsp_valid, host_rsp_error, input logic host_rsp_ready,
    output logic [127:0] host_rsp_data,
    input logic host_wr_valid, output logic host_wr_ready,
    input logic [127:0] host_wr_data, input logic [15:0] host_wr_keep,
    input logic fence_valid, output logic fence_ack, fence_error,
    output logic tx_valid, tx_last, input logic tx_ready,
    output logic [127:0] tx_data, output logic [15:0] tx_keep,
    input logic rx_valid, rx_last, output logic rx_ready,
    input logic [127:0] rx_data, input logic [15:0] rx_keep
);
    typedef enum logic [3:0] {IDLE,TX_HDR,TX_META,TX_DATA,RX_HDR,RX_META,RX_DATA,
                              RX_DRAIN,READ_RESULT,FENCE_RESULT} state_t;
    typedef enum logic [1:0] {READ,WRITE,FENCE} operation_t;
    state_t state;
    operation_t op;
    logic [63:0] addr, latest_write;
    logic [15:0] rid;
    logic [4:0] count;
    logic [127:0] payload, rx_header;
    logic bad, malformed_write, writes_since_fence, discard_epoch;
    wire [7:0] tag=op==FENCE ? 8'd8 : 8'd0;
    wire [4:0] occupied={3'b0,addr[1:0]}+count;
    wire [2:0] ndw=3'((occupied+5'd3)>>2);
    wire [15:0] byte_en=(16'hffff>>(5'd16-count))<<addr[1:0];
    logic [3:0] last_be;
    logic [15:0] keep_dw;
    always_comb begin
        case(ndw)
            1: begin last_be=0; keep_dw=16'h000f; end
            2: begin last_be=byte_en[7:4]; keep_dw=16'h00ff; end
            3: begin last_be=byte_en[11:8]; keep_dw=16'h0fff; end
            default: begin last_be=byte_en[15:12]; keep_dw=16'hffff; end
        endcase
    end
    wire wide_addr=|addr[63:32];
    wire [7:0] fmt={1'b0,op==WRITE,wide_addr,5'b0};
    wire can_start=!rst && permitted && client_active && !discard_epoch && !quarantine_fault && state==IDLE;
    assign requester_idle=state==IDLE && !writes_since_fence && !quarantine_fault;
    assign host_rd_ready=can_start && !fence_valid && nonposted_credit;
    assign host_wr_ready=can_start && !fence_valid && !host_rd_valid && posted_credit;
    assign host_rsp_valid=!rst && client_active && !discard_epoch && state==READ_RESULT;
    assign fence_ack=!rst && client_active && !discard_epoch && state==FENCE_RESULT;
    assign host_rsp_error=bad; assign fence_error=bad;
    assign tx_valid=!rst && (state==TX_HDR || state==TX_META || state==TX_DATA);
    assign tx_keep=state==TX_DATA ? keep_dw : 16'hffff;
    assign tx_last=state==TX_DATA || (state==TX_META && op!=WRITE);
    assign take_posted=tx_valid && tx_ready && state==TX_HDR && op==WRITE;
    assign take_nonposted=tx_valid && tx_ready && state==TX_HDR && op!=WRITE;
    always_comb begin
        tx_data=0;
        if (state==TX_HDR) begin
            tx_data[31:24]=fmt; tx_data[9:0]=10'(ndw);
            tx_data[63:32]={rid,tag,last_be,byte_en[3:0]};
            if(wide_addr) begin
                tx_data[95:64]=addr[63:32]; tx_data[127:96]={addr[31:2],2'b0};
            end else tx_data[95:64]={addr[31:2],2'b0};
        end else if (state==TX_DATA) tx_data=payload<<{addr[1:0],3'b0};
    end
    assign rx_ready=!rst && (state==RX_HDR || state==RX_META || state==RX_DATA || state==RX_DRAIN);
    wire hdr_ok=rx_header[31:24]==8'h4a && !rx_header[23] && rx_header[22:20]==0 &&
                !rx_header[19] && !rx_header[18] && rx_header[15:12]==0 &&
                rx_header[9:0]==10'(ndw) && rx_header[47:44]==0 &&
                rx_header[43:32]==12'(count) && rx_header[95:80]==rid &&
                rx_header[79:72]==tag && rx_header[70:64]==addr[6:0];
    wire meta_ok=rx_keep==16'hffff && !rx_data[46] && rx_data[34:32]==0 && !rx_data[29];
    wire [15:0] compact_mask=16'hffff>>(5'd16-host_bytes);
    always_ff @(posedge clk) begin
        if(rst) begin state<=IDLE; bad<=0; malformed_write<=0; writes_since_fence<=0; discard_epoch<=0; quarantine_fault<=0; end
        else begin
        if (!client_active) discard_epoch<=1;
        case(state)
            IDLE: begin
                bad<=0;
                if (discard_epoch || !client_active) begin
                    if (writes_since_fence && permitted && nonposted_credit && !quarantine_fault) begin
                        op<=FENCE; addr<=latest_write; count<=1; state<=TX_HDR;
                    end else if (!writes_since_fence && client_active) discard_epoch<=0;
                end else if (can_start && fence_valid && nonposted_credit) begin
                    op<=FENCE; addr<=latest_write; count<=1; rid<=requester_id;
                    if(writes_since_fence) state<=TX_HDR;
                    else begin bad<=1; state<=FENCE_RESULT; end
                end else if (host_rd_valid && host_rd_ready) begin
                    op<=READ; addr<=host_addr; count<=host_bytes; rid<=requester_id;
                    if(host_bytes==0 || 6'(host_bytes)+6'(host_addr[3:0])>16) begin
                        bad<=1; state<=READ_RESULT;
                    end else state<=TX_HDR;
                end else if (host_wr_valid && host_wr_ready) begin
                    op<=WRITE; addr<=host_addr; count<=host_bytes; rid<=requester_id;
                    payload<=host_wr_data;
                    // packet_ddr_dma guarantees a dense mask and a bounded span.
                    // A broken requester contract fails the following descriptor fence.
                    if(host_bytes==0 || 6'(host_bytes)+6'(host_addr[3:0])>16 || host_wr_keep!=compact_mask)
                        malformed_write<=1;
                    else begin latest_write<=host_addr; writes_since_fence<=1; state<=TX_HDR; end
                end
            end
            TX_HDR: if(tx_ready) state<=TX_META;
            TX_META: if(tx_ready) state<=op==WRITE ? TX_DATA : RX_HDR;
            TX_DATA: if(tx_ready) state<=IDLE;
            RX_HDR: if(rx_valid) begin
                rx_header<=rx_data;
                if(rx_keep==16'hffff && !rx_last) state<=RX_META;
                else begin bad<=1; state<=rx_last ? (op==FENCE ? FENCE_RESULT : READ_RESULT) : RX_DRAIN; end
            end
            RX_META: if(rx_valid) begin
                if(hdr_ok && meta_ok && !rx_last) state<=RX_DATA;
                else begin bad<=1; state<=rx_last ? (op==FENCE ? FENCE_RESULT : READ_RESULT) : RX_DRAIN; end
            end
            RX_DATA: if(rx_valid) begin
                host_rsp_data<=rx_data>>{addr[1:0],3'b0};
                bad<=!rx_last || rx_keep!=keep_dw || (op==FENCE && malformed_write);
                state<=rx_last ? (op==FENCE ? FENCE_RESULT : READ_RESULT) : RX_DRAIN;
            end
            RX_DRAIN: if(rx_valid && rx_last) state<=op==FENCE ? FENCE_RESULT : READ_RESULT;
            READ_RESULT: if(host_rsp_ready || discard_epoch || !client_active) state<=IDLE;
            FENCE_RESULT: if(fence_valid || discard_epoch || !client_active) begin
                if (bad) quarantine_fault<=1;
                malformed_write<=0; writes_since_fence<=0; state<=IDLE;
            end
            default: state<=IDLE;
        endcase
        end
    end
endmodule
