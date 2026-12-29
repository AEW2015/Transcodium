`timescale 1ns/1ps
module av2_job #(parameter integer WIDTH=320, HEIGHT=240) (
    input logic clk,reset,start,
    output logic available,
    input logic [63:0] id,
    input logic pix_valid,pix_last,
    input logic [31:0] pix_data,
    output logic pix_ready,result_valid,result_last,
    output logic [63:0] result_data,
    input logic result_ready,
    output logic error,
    input wire ddr_reset_n, ddr_trained,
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
    output wire [255:0] ddr_snapshot
);
    // One outstanding full-width beat. Never withdraw a pending request on
    // session reset. Drain its response before accepting another descriptor.
    localparam integer BYTES=WIDTH*HEIGHT*3/2;
    localparam logic [13:0] FINAL_BEAT=14'(BYTES/32-1);
    localparam logic [18:0] FINAL_WORD=19'd287743;
    typedef enum logic [4:0] {IDLE,HEADER,FILL,WRITE,BRESP,PAD,READ,RDATA,
        FEED,WAIT_OBU,META,PACK,FLUSH,TRAIL,FAIL} state_t;
    state_t state;
    logic [63:0] frame,stamp,packed_bytes;
    logic [18:0] word_idx;
    logic [13:0] beat;
    logic [2:0] lane;
    logic [255:0] buf256;
    logic aw_sent,w_sent,abandon;
    logic [31:0] crc,expected,elapsed;
    logic [15:0] nbytes,accepted;
    logic key;
    function automatic [31:0] update_crc(input logic [31:0] seed,input logic [31:0] d,input integer bits);
        logic [31:0] c;
        begin
            c=seed^d;
            for(integer k=0;k<bits;k=k+1) c=(c>>1)^(32'hedb88320 & {32{c[0]}});
            update_crc=c;
        end
    endfunction
    // The 1024-entry camera FIFO can be backpressured at every lane.
    // Start the raw raster immediately after the complete descriptor.
    // Original word 1 retains the default. Extended header word 0x3401xxxx
    // carries a byte ceiling only for the first descriptor of a GOP.
    wire [4:0] frame_no;
    wire coded34=pix_data[31:16]==16'h3401 && pix_data[15:0]>=16'd9975 &&
           pix_data[15:0]<=16'd10500 && frame_no==0;
    wire header34=pix_data==1 || coded34;
    wire job_fetch=state==HEADER && word_idx==7 && pix_valid && header34 && !pix_last;
    logic [13:0] cap34;
    always_ff @(posedge clk)
        if(job_fetch)cap34<=coded34 ? pix_data[13:0] : 14'd10500;
    assign available=state==IDLE && core_idle && ddr_reset_n && !reset;
    assign pix_ready=state==HEADER || (state==FILL && in_ready) || state==PAD;
    assign axi_awvalid=0;
    assign axi_wvalid=0;
    assign axi_arvalid=0;
    assign axi_bready=0;
    assign axi_rready=0;
    assign axi_awburst=0;
    assign axi_arburst=0;
    assign axi_awid=0;
    assign axi_arid=0;
    assign axi_awaddr=0;
    assign axi_araddr=0;
    assign axi_awlen=0;
    assign axi_arlen=0;
    assign axi_awqos=0;
    assign axi_arqos=0;
    assign axi_awsize=0;
    assign axi_arsize=0;
    assign axi_wdata=0;
    assign axi_wlast=0;
    assign axi_wstrb=0;
    assign error=state==FAIL;
    assign ddr_fault=error;
    assign ddr_snapshot={160'd0,frame,ddr_trained,26'b0,state};
    wire [7:0] out_data;
    wire out_valid,out_ready,out_first,out_last,out_abort,out_key;
    wire [15:0] out_length;
    wire restart=reset||!ddr_reset_n||error;
    wire accepting,core_done,core_idle,core_fault;

    
    wire in_ready=lane[1:0]!=3||accepting;
    core13 core(.clk,.cap34,.hard_reset(restart),.rolling(),.backlog(),.room30(),.bypassed(),.wide(),.far_count(),
       .start(job_fetch),.seed(),
       .input_valid(state==FILL&&lane[1:0]==3&&pix_valid),.input_ready(accepting),
       .input_data({pix_data,buf256[95:0]}),.ready(core_idle),.done(core_done),.fault(core_fault),
       .out_valid,.out_ready,.out_first,.out_last,.out_abort,.out_key,.out_data,.out_length,
       .frame_no,.queued(),.balance(),.map_bits(),.passes(),.mv_write(),.mv_addr(),
       .mv_data(),.recon_valid(),.recon_addr(),.recon_data(),.phase());
    assign out_ready=state==PACK;
    assign result_valid=state==META || state==FLUSH || state==TRAIL;
    assign result_last=state==TRAIL;
    always_comb begin
        result_data=packed_bytes;
        if(state==META) case(lane)
            0: result_data={nbytes,7'b0,key,8'd1,32'h32415643};
            1: result_data=frame;
            2: result_data=stamp;
            default: result_data={expected,16'(HEIGHT),16'(WIDTH)};
        endcase
        if(state==TRAIL) result_data={elapsed,~crc};
    end
    always_ff @(posedge clk) begin
        if(!ddr_reset_n || reset)begin
            state<=IDLE; elapsed<=0; frame<=0;
        end else begin
            if(state!=IDLE && state!=TRAIL) elapsed<=elapsed+1;
            if(pix_ready && pix_valid) word_idx<=word_idx+1;
            case(state)
                IDLE: if(start && available) begin
                    state<=HEADER; word_idx<=0; frame<=id; elapsed<=0;
                    lane<=0; crc<='1;
                end
                HEADER: if(pix_valid) case(word_idx[2:0])
                    0: if(pix_data!=32'h32415643) state<=FAIL;
                    1: if(pix_data!=BYTES) state<=FAIL;
                    2: if(pix_data!=frame[31:0]) state<=FAIL;
                    3: if(pix_data!=frame[63:32]) state<=FAIL;
                    4: stamp[31:0]<=pix_data;
                    5: stamp[63:32]<=pix_data;
                    6: expected<=pix_data;
                    7: state<=header34 ? FILL : FAIL;
                endcase
                FILL: if(pix_valid && pix_ready)begin
                    buf256[95:0]<={pix_data,buf256[95:32]};
                    crc<=update_crc(crc,pix_data,32);
                    lane<=lane+1'b1;
                    if(word_idx==19'(7+BYTES/4))begin state<=PAD; lane<=0; end
                end
                PAD: if(~crc!=expected) state<=FAIL;
                    else if(pix_valid && pix_last) state<=WAIT_OBU;
                WAIT_OBU: if(out_valid) begin
                        state<=out_first && !out_abort && out_length!=0 ? META : FAIL;
                        nbytes<=out_length; key<=out_key; accepted<=0; crc<='1;
                    end
                META: if(result_ready) begin
                    if(lane==3) begin lane<=0; packed_bytes<=0; state<=PACK; end
                    else lane<=lane+1'b1;
                end
                PACK: if(out_valid) begin
                    crc<=update_crc(crc,{24'd0,out_data},8);
                    packed_bytes[lane*8+:8]<=out_data;
                    accepted<=accepted+1'b1; lane<=lane+1'b1;
                    if(out_abort || out_last!=(accepted+1'b1==nbytes)) state<=FAIL;
                    else if(lane==7 || out_last) state<=FLUSH;
                end
                FLUSH: if(result_ready) begin
                    packed_bytes<=0; state<=accepted==nbytes ? TRAIL : PACK;
                end
                TRAIL: if(result_ready) state<=IDLE;
                default: state<=FAIL;
            endcase
            if(core_fault)state<=FAIL;
            if(pix_ready && pix_valid && pix_last!=(word_idx==FINAL_WORD)) state<=FAIL;
        end
    end
endmodule
