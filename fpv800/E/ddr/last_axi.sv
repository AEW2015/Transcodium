`timescale 1ns/1ps
// In-order, one outstanding AXI burst per direction. The inactive region is
// written and read back in full before any commit. Two 272-byte records
// occupy exactly 17 AXI words. Reset must include the AXI port/controller.
module last_axi #(
    parameter logic [29:0] BASE = 30'h01000000,
    parameter integer TIMEOUT = 32768
) (
    input  logic codec_clk, axi_clk, reset_n, trained,
    input  logic frame_valid, key, abort_frame, commit_valid,
    input  logic [2:0] profile,
    output logic frame_ready, drained, commit_ready, commit_done, busy, fault,
    input  logic rd_ready, wr_valid,
    input  logic [127:0] wr_data,
    output logic rd_valid, wr_ready,
    output logic [127:0] rd_data,
    // Codec-domain counters, stable after drain.
    output logic [31:0] starvation, write_stalls, drain_wait,
    output logic [17:0] reads_consumed, writes_accepted,
    output logic [127:0] read_check, write_check,
    // AXI-domain status. Sample via a handshake or a snapshot FIFO.
    output logic [7:0] error_code,
    output logic committed_valid, committed_bank,
    output logic [2:0] committed_profile,
    output logic [31:0] generation, prior_beats, verify_beats, write_beats,
    output logic [31:0] prior_bursts, verify_bursts, write_bursts, write_replies,
    output logic [31:0] read_wait, write_wait, max_first_latency,
    output logic [6:0] max_prefetch, max_gather,
    output logic [31:0] fifo_hold, fifo_empty, first_latency,
    output logic latency_valid, latency_verify,
    output logic [3:0] axi_awid, axi_arid, axi_awqos, axi_arqos,
    output logic [29:0] axi_awaddr, axi_araddr,
    output logic [7:0] axi_awlen, axi_arlen,
    output logic [2:0] axi_awsize, axi_arsize,
    output logic [1:0] axi_awburst, axi_arburst,
    output logic axi_awvalid, axi_arvalid, axi_wvalid, axi_wlast,
    input  logic axi_awready, axi_arready, axi_wready,
    output logic [255:0] axi_wdata,
    output logic [31:0] axi_wstrb,
    input  logic [3:0] axi_rid, axi_bid,
    input  logic [1:0] axi_rresp, axi_bresp,
    input  logic [255:0] axi_rdata,
    input  logic axi_rvalid, axi_rlast, axi_bvalid,
    output logic axi_rready, axi_bready
);
    // Two 4 MiB slots. The largest picture consumes 2,219,520 bytes.
    localparam logic [29:0] STRIDE=30'h00400000;
    function automatic [16:0] beats(input logic [2:0] p);
        case(p)
            0: beats=17'd8160;  // 640x384
            1: beats=17'd15232; // 896x512
            2: beats=17'd18360; // 960x576
            3: beats=17'd32640; // 1280x768
            4: beats=17'd69360; // 1920x1088
            default: beats='0;
        endcase
    endfunction
    function automatic [6:0] span(input logic [29:0] addr, input logic [16:0] left);
        logic [7:0] page;
        logic [6:0] limit;
        begin
            page=8'd128-{1'b0,addr[11:5]};
            limit=page<64 ? page[6:0] : 7'd64;
            span=left<{10'b0,limit} ? left[6:0] : limit;
        end
    endfunction
    function automatic [127:0] fold(input logic [127:0] prev,word_in);
        fold={prev[126:0],1'b0}^(prev[127]?128'h87:128'd0)^word_in;
    endfunction

    (* async_reg="true", syn_preserve=1 *) logic [2:0] codec_release,axi_release;
    always_ff @(posedge codec_clk or negedge reset_n)
        if(!reset_n) codec_release<=0;
        else codec_release<={codec_release[1:0],1'b1};
    always_ff @(posedge axi_clk or negedge reset_n)
        if(!reset_n) axi_release<=0;
        else axi_release<={axi_release[1:0],1'b1};
    wire c_n=codec_release[2], a_n=axi_release[2];
    logic bad,ever_online;
    logic kill_c;
    (* async_reg="true", syn_preserve=1 *) logic [1:0] fault_c, online_c, abort_a;
    logic [7:0] qualified;
    logic online;
    always_ff @(posedge axi_clk or negedge a_n)
        if(!a_n) online<=0;
        else online<= &qualified && trained && !bad;
    always_ff @(posedge codec_clk or negedge c_n)
        if (!c_n) begin fault_c<=0; online_c<=0; end
        else begin fault_c<={fault_c[0],bad}; online_c<={online_c[0],online}; end
    always_ff @(posedge axi_clk or negedge a_n)
        if (!a_n) begin abort_a<=0; qualified<=0; end
        else begin
            abort_a<={abort_a[0],kill_c};
            qualified<=trained ? {qualified[6:0],1'b1} : 0;
        end

    wire desc_ready,desc_valid,desc_accept,req_valid;
    wire [4:0] descriptor;
    wire [4:0] req_data;
    wire rsp_valid,rsp_ready,rsp_ack,evt_valid,evt_ack;
    wire in_ready,in_valid,in_take;
    wire [255:0] in_word;
    wire out_ready,out_valid,out_take;
    wire [255:0] out_word;
    logic [127:0] lo;
    logic wr_hi,rd_hi;
    wire packed_ready,unpack_valid;
    wire [255:0] unpack_word;
    wire pack_valid;
    stream_cdc #(.WIDTH(5),.ADDRESS_BITS(2)) commands (
        .reset_n,.source_clk(codec_clk),.source_valid(req_valid),.source_data(req_data),
        .source_ready(desc_ready),.sink_clk(axi_clk),.sink_valid(desc_valid),
        .sink_data(descriptor),.sink_ready(desc_accept));
    stream_cdc #(.WIDTH(1),.ADDRESS_BITS(2)) status (
        .reset_n,.source_clk(axi_clk),.source_valid(rsp_valid),.source_data(rsp_ack),
        .source_ready(rsp_ready),.sink_clk(codec_clk),.sink_valid(evt_valid),
        .sink_data(evt_ack),.sink_ready(1'b1));
    stream_cdc #(.WIDTH(256),.ADDRESS_BITS(5)) replacements (
        .reset_n,.source_clk(codec_clk),.source_valid(pack_valid),.source_data({wr_data,lo}),
        .source_ready(packed_ready),.sink_clk(axi_clk),.sink_valid(in_valid),
        .sink_data(in_word),.sink_ready(in_ready));
    stream_cdc #(.WIDTH(256),.ADDRESS_BITS(5)) predictions (
        .reset_n,.source_clk(axi_clk),.source_valid(out_valid),.source_data(out_word),
        .source_ready(out_ready),.sink_clk(codec_clk),.sink_valid(unpack_valid),
        .sink_data(unpack_word),.sink_ready(out_take));

    // Codec. A DRAIN acknowledgment cannot retire pixels still in the FIFO.
    logic hold_commit,drain_seen,active_key;
    logic [17:0] expected;
    wire complete_read=active_key || reads_consumed==expected;
    wire complete_write=writes_accepted==expected;
    assign fault=kill_c || fault_c[1];
    wire alive=c_n && !fault && !abort_frame;
    wire run=alive && busy && !hold_commit;
    assign drained=run && drain_seen && complete_read && complete_write;
    assign frame_ready=alive && online_c[1] && !busy && desc_ready;
    assign commit_ready=drained && desc_ready;
    assign req_valid=alive && ((!busy && online_c[1] && frame_valid) ||
                              (drained && commit_valid));
    assign req_data=busy ? 5'b10000 : {1'b0,key,profile};
    assign wr_ready=run && !complete_write && (!wr_hi || packed_ready);
    assign pack_valid=run && !complete_write && wr_hi && wr_valid;
    assign rd_valid=run && !complete_read && unpack_valid;
    assign rd_data=rd_hi ? unpack_word[255:128] : unpack_word[127:0];
    assign out_take=rd_valid && rd_ready && rd_hi;
    always_ff @(posedge codec_clk or negedge c_n) begin
        if (!c_n) begin
            busy<=0; hold_commit<=0; drain_seen<=0; active_key<=0;
            kill_c<=0; wr_hi<=0; rd_hi<=0; expected<=0; commit_done<=0;
            reads_consumed<=0; writes_accepted<=0; starvation<=0; write_stalls<=0;
            drain_wait<=0; read_check<=0; write_check<=0;
        end else begin
            commit_done<=0;
            if (abort_frame) kill_c<=1;
            if (frame_valid && frame_ready) begin
                busy<=1; active_key<=key; expected<={beats(profile),1'b0};
                wr_hi<=0; rd_hi<=0; drain_seen<=0; hold_commit<=0;
                reads_consumed<=0; writes_accepted<=0; starvation<=0; write_stalls<=0;
                drain_wait<=0; read_check<=0; write_check<=0;
            end
            if (run && !complete_read && rd_ready && !rd_valid) starvation<=starvation+1'b1;
            if (run && wr_valid && !wr_ready) write_stalls<=write_stalls+1'b1;
            if (run && complete_write && complete_read && !drain_seen) drain_wait<=drain_wait+1'b1;
            if (wr_valid && wr_ready) begin
                wr_hi<=~wr_hi; writes_accepted<=writes_accepted+1'b1;
                write_check<=fold(write_check,wr_data);
            end
            if (rd_ready && rd_valid) begin
                rd_hi<=~rd_hi; reads_consumed<=reads_consumed+1'b1;
                read_check<=fold(read_check,rd_data);
            end
            if (commit_valid && commit_ready) hold_commit<=1;
            if (evt_valid && alive) begin
                if (!busy || evt_ack!=hold_commit) kill_c<=1;
                else if (evt_ack) begin busy<=0; hold_commit<=0; commit_done<=1; end
                else drain_seen<=1;
            end
        end
    end
    always_ff @(posedge codec_clk) if (wr_ready && wr_valid && !wr_hi) lo<=wr_data;

    // AXI. RESP errors and aborted frames require a coordinated port reset.
    // VALID survives a stall, even if the supervisor has requested reset.
    typedef enum logic [2:0] {IDLE,RUN,DRAIN_MSG,WAIT_COMMIT,COMMIT_MSG} ctl_t;
    typedef enum logic [2:0] {GATHER,PRIME,PUT,REPLY,CHECK,WEND} wstate_t;
    typedef enum logic [1:0] {RIDLE,ADDR,DATA} rstate_t;
    ctl_t ctl;
    wstate_t ws;
    rstate_t rs;
    logic next_bank;
    logic [2:0] shape;
    logic [16:0] remain_w,remain_r;
    logic [29:0] waddr,raddr;
    logic [6:0] wlen,rlen,wpos,rpos,buf_count;
    logic [5:0] buf_index;
    logic waddr_sent,checking;
    logic [255:0] wq,read_q,single_q;
    logic bypass_q;
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [255:0] wbuf[0:63];
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [255:0] rbuf[0:63];
    wire accept_cmd=desc_accept && desc_valid;
    wire start=accept_cmd && ctl==IDLE;
    wire next_is_key=descriptor[3];
    wire [2:0] next_shape=descriptor[2:0];
    wire [16:0] next_size=beats(next_shape);
    wire [29:0] work_base=committed_bank ? BASE : BASE+STRIDE;
    wire [29:0] old_base=committed_bank ? BASE+STRIDE : BASE;
    wire [29:0] wnext=waddr+{18'd0,wlen,5'd0};
    wire [29:0] rnext=raddr+{18'd0,rlen,5'd0};
    wire [16:0] wleft=remain_w-{10'd0,wlen};
    wire [16:0] rleft=remain_r-{10'd0,rlen};
    wire running=ctl==RUN && online && trained && !bad && !abort_a[1];
    assign desc_accept=online && trained && !bad && !abort_a[1] && (ctl==IDLE || ctl==WAIT_COMMIT);
    assign rsp_valid=!bad && (ctl==DRAIN_MSG || ctl==COMMIT_MSG);
    assign rsp_ack=ctl==COMMIT_MSG;
    assign in_ready=running && ws==GATHER;
    assign in_take=in_ready && in_valid;
    assign out_valid=running && buf_count!=0;
    assign out_word=bypass_q ? single_q : read_q;

    assign axi_awid=0; assign axi_arid=0;
    assign axi_awsize=3'd5; assign axi_arsize=3'd5;
    assign axi_awburst=2'b01; assign axi_arburst=2'b01;
    assign axi_awqos=0; assign axi_arqos=0;
    assign axi_wstrb='1;
    assign axi_awaddr=waddr;
    assign axi_awlen={1'b0,wlen}-1'b1;
    assign axi_awvalid=ws==PUT && !waddr_sent;
    assign axi_wvalid=ws==PUT && wpos!=wlen;
    assign axi_wdata=wq;
    assign axi_wlast=wpos+1'b1==wlen;
    assign axi_bready=ws==REPLY;
    assign axi_arvalid=rs==ADDR;
    assign axi_araddr=checking ? waddr : raddr;
    assign axi_arlen={1'b0,rlen}-1'b1;
    assign axi_rready=rs==DATA;
    wire aw_take=axi_awvalid && axi_awready;
    wire w_take=axi_wvalid && axi_wready;
    wire b_take=axi_bvalid && axi_bready;
    wire ar_take=axi_arvalid && axi_arready;
    wire r_take=axi_rvalid && axi_rready;
    wire wlast=wpos+1'b1==wlen;
    wire rlast=rpos+1'b1==rlen;
    wire check_done=r_take && rlast && checking;
    wire drain_done=ws==WEND && rs==RIDLE && remain_r==0 && buf_count==0;
    // Synchronous gather/readback memory. Both address and data channels
    // run independently, even with W accepted first.
    wire prime=ws==PRIME || (ar_take && checking);
    wire advance_w=w_take && !wlast;
    wire advance_cmp=r_take && checking && !rlast;
    wire [5:0] widx=prime ? 6'd0 : ((advance_w ? wpos[5:0] : rpos[5:0])+1'b1);
    wire first_prefetch=r_take && !checking && rlast;
    wire [5:0] ridx=first_prefetch ? 6'd0 : buf_index+1'b1;
    always_ff @(posedge axi_clk) begin
        if(in_take) wbuf[wpos[5:0]]<=in_word;
        if(prime || advance_w || advance_cmp) wq<=wbuf[widx];
        if(r_take && !checking) rbuf[rpos[5:0]]<=axi_rdata;
        if(first_prefetch || (out_valid && out_ready)) read_q<=rbuf[ridx];
    end
    // For a one-beat prefetch, bypass the just-written memory location.
    always_ff @(posedge axi_clk) if (r_take && !checking && rlast) single_q<=axi_rdata;

    always_ff @(posedge axi_clk or negedge a_n) begin
        if(!a_n) begin
            ws<=WEND; waddr_sent<=0; wpos<=0; wlen<=0; remain_w<=0; waddr<=0;
        end else if(start) begin
            waddr<=work_base; remain_w<=next_size; wlen<=span(work_base,next_size);
            waddr_sent<=0; wpos<=0; ws<=GATHER;
        end else case(ws)
            GATHER: if(in_take) begin
                if(wlast) begin ws<=PRIME; wpos<=0; end
                else wpos<=wpos+1'b1;
            end
            PRIME: if(running) ws<=PUT;
            PUT: begin
                if(aw_take) waddr_sent<=1;
                if(w_take) wpos<=wpos+1'b1;
                if((waddr_sent || aw_take) && (wpos==wlen || (w_take && wlast))) ws<=REPLY;
            end
            REPLY: if(b_take) ws<=CHECK;
            CHECK: if(check_done) begin
                remain_w<=wleft; waddr<=wnext; wpos<=0; wlen<=span(wnext,wleft);
                waddr_sent<=0; ws<=wleft==0 ? WEND : GATHER;
            end
            default: ;
        endcase
    end
    always_ff @(posedge axi_clk or negedge a_n) begin
        if(!a_n) begin
            rs<=RIDLE; checking<=0; rlen<=0; rpos<=0; remain_r<=0;
            buf_count<=0; buf_index<=0; raddr<=0; bypass_q<=0;
        end else if(start) begin
            rs<=RIDLE; checking<=0; raddr<=old_base; rpos<=0;
            remain_r<=next_is_key ? 0 : next_size;
            buf_index<=0; buf_count<=0; bypass_q<=0;
        end else begin
            if(out_valid && out_ready) begin buf_count<=buf_count-1'b1; buf_index<=buf_index+1'b1; end
            case(rs)
                RIDLE: if(running) begin
                    if(ws==CHECK) begin rlen<=wlen; checking<=1; rs<=ADDR; end
                    else if(remain_r!=0 && buf_count==0) begin
                        rlen<=span(raddr,remain_r); checking<=0; rs<=ADDR;
                    end
                end
                ADDR: if(ar_take) begin rs<=DATA; rpos<=0; end
                DATA: if(r_take) begin
                    if(rlast) begin
                        rs<=RIDLE;
                        if(!checking) begin
                            raddr<=rnext; remain_r<=rleft;
                            buf_count<=rlen; buf_index<=0; bypass_q<=rlen==1;
                        end
                    end else rpos<=rpos+1'b1;
                end
                default: rs<=RIDLE;
            endcase
        end
    end

    logic [31:0] w_age,r_age,latency;
    // A sample is registered for each accepted first data beat. The board
    // may histogram first_latency when latency_valid, selecting prior or verify.
    always_ff @(posedge axi_clk or negedge a_n) begin
        if(!a_n) begin
            fifo_hold<=0; fifo_empty<=0; first_latency<=0;
            latency_valid<=0; latency_verify<=0;
        end else begin
            latency_valid<=r_take && rpos==0;
            if(r_take && rpos==0) begin
                first_latency<=latency;
                latency_verify<=checking;
            end
            if(start) begin fifo_hold<=0; fifo_empty<=0; end
            else begin
                if(out_valid && !out_ready) fifo_hold<=fifo_hold+1'b1;
                if(in_ready && !in_valid) fifo_empty<=fifo_empty+1'b1;
            end
        end
    end
    wire w_waiting=ws==PUT || ws==REPLY;
    wire r_waiting=rs!=RIDLE;
    wire w_timeout=w_waiting && !(aw_take || w_take || b_take) && w_age>=TIMEOUT-1;
    wire r_timeout=r_waiting && !(ar_take || r_take) && r_age>=TIMEOUT-1;
    logic [7:0] cause;
    always_comb begin
        cause=0;
        if(abort_a[1]) cause=1;
        else if(!trained && (ever_online || online)) cause=2;
        else if(accept_cmd && descriptor[4]!=(ctl==WAIT_COMMIT)) cause=3;
        else if(start && (next_size==0 || (!next_is_key && (!committed_valid ||
                                    committed_profile!=next_shape)))) cause=4;
        else if(axi_bvalid && ws!=REPLY) cause=5;
        else if(axi_rvalid && rs!=DATA) cause=6;
        else if(b_take && (axi_bid!=0 || axi_bresp!=0)) cause=7;
        else if(r_take && (axi_rid!=0 || axi_rresp!=0)) cause=8;
        else if(r_take && axi_rlast!=rlast) cause=9;
        else if(r_take && checking && axi_rdata!=wq) cause=10;
        else if(w_timeout) cause=11;
        else if(r_timeout) cause=12;
    end

    always_ff @(posedge axi_clk or negedge a_n) begin
        if(!a_n) begin
            ctl<=IDLE; error_code<=0; bad<=0; ever_online<=0; committed_valid<=0; committed_bank<=0;
            committed_profile<=0; generation<=0; next_bank<=0; shape<=0;
        end else if(!bad) begin
            if(online) ever_online<=1;
            if(cause!=0) begin error_code<=cause; bad<=1; end
            else case(ctl)
                IDLE: if(start) begin next_bank<=~committed_bank; shape<=next_shape; ctl<=RUN; end
                RUN: if(drain_done) ctl<=DRAIN_MSG;
                DRAIN_MSG: if(rsp_ready) ctl<=WAIT_COMMIT;
                WAIT_COMMIT: if(accept_cmd) begin
                    committed_valid<=1; committed_bank<=next_bank;
                    committed_profile<=shape; generation<=generation+1'b1; ctl<=COMMIT_MSG;
                end
                COMMIT_MSG: if(rsp_ready) ctl<=IDLE;
                default: ctl<=IDLE;
            endcase
        end
    end
    always_ff @(posedge axi_clk or negedge a_n) begin
        if(!a_n) begin
            w_age<=0; r_age<=0; latency<=0; max_first_latency<=0;
            prior_beats<=0; verify_beats<=0; write_beats<=0;
            prior_bursts<=0; verify_bursts<=0; write_bursts<=0;
            write_replies<=0; read_wait<=0; write_wait<=0; max_prefetch<=0; max_gather<=0;
        end else if(start) begin
            w_age<=0; r_age<=0; latency<=0; max_first_latency<=0;
            prior_beats<=0; verify_beats<=0; write_beats<=0;
            prior_bursts<=0; verify_bursts<=0; write_bursts<=0;
            write_replies<=0; read_wait<=0; write_wait<=0; max_prefetch<=0; max_gather<=0;
        end else begin
            if(w_waiting && !(aw_take || w_take || b_take)) begin
                w_age<=w_age+1'b1; write_wait<=write_wait+1'b1;
            end else w_age<=0;
            if(r_waiting && !(ar_take || r_take)) begin
                r_age<=r_age+1'b1; read_wait<=read_wait+1'b1;
            end else r_age<=0;
            if(ar_take) latency<=1;
            else if(rs==DATA && rpos==0 && !r_take) latency<=latency+1'b1;
            if(r_take && rpos==0 && latency>max_first_latency) max_first_latency<=latency;
            if(aw_take) write_bursts<=write_bursts+1'b1;
            if(w_take) write_beats<=write_beats+1'b1;
            if(b_take) write_replies<=write_replies+1'b1;
            if(ar_take && checking) verify_bursts<=verify_bursts+1'b1;
            if(ar_take && !checking) prior_bursts<=prior_bursts+1'b1;
            if(r_take && checking) verify_beats<=verify_beats+1'b1;
            if(r_take && !checking) prior_beats<=prior_beats+1'b1;
            if(buf_count>max_prefetch) max_prefetch<=buf_count;
            if(in_take && wpos+1'b1>max_gather) max_gather<=wpos+1'b1;
        end
    end
`ifdef VERILATOR
    initial begin
        if(BASE[4:0]!=0 || BASE>30'h3f800000 || TIMEOUT<16)
            $fatal(1,"invalid AXI store address or timeout");
    end
    always_ff @(posedge axi_clk) if (a_n && running) begin
        if(axi_arvalid && (rlen==0 || rlen>64 || axi_araddr[4:0]!=0))
            $fatal(1,"bad AR parameters");
        if(axi_awvalid && (wlen==0 || wlen>64 || axi_awaddr[4:0]!=0))
            $fatal(1,"bad AW parameters");
    end
`endif
endmodule
