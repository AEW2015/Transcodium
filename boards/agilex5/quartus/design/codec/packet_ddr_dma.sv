// One ordered compressed-packet DMA descriptor at a time. The GTS requester
// packs its byte-addressed transfers at byte zero. AXI uses aligned 32-byte
// single beats with WSTRB. A write is visible only after B or a PCIe fence.
module packet_ddr_dma (
    input logic host_clk, memory_clk, flush_async, memory_reset,
    input logic requester_ready, memory_ready,
    output logic host_active, memory_active, memory_idle, recovery_required,
    input logic [31:0] session_id,
    input logic cmd_valid, cmd_to_host, cmd_eos,
    output logic cmd_ready,
    input logic [31:0] cmd_session, cmd_sequence, cmd_length, host_capacity, ddr_capacity,
    input logic [63:0] cmd_pts, cmd_host_addr,
    input logic [32:0] cmd_ddr_addr,
    output logic done_valid, done_to_host, done_eos,
    input logic done_ready,
    output logic [2:0] done_status,
    output logic [31:0] done_session, done_sequence, done_length,
    output logic [63:0] done_pts,

    output logic host_rd_valid,
    input logic host_rd_ready,
    output logic [63:0] host_addr,
    output logic [4:0] host_bytes,
    input logic host_rsp_valid, host_rsp_error,
    output logic host_rsp_ready,
    input logic [127:0] host_rsp_data,
    output logic host_wr_valid,
    input logic host_wr_ready,
    output logic [127:0] host_wr_data,
    output logic [15:0] host_wr_keep,
    output logic fence_valid,
    input logic fence_ack, fence_error,

    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [6:0] arid, output logic [7:0] arlen, output logic [2:0] arsize,
    output logic [1:0] arburst, input logic rvalid, output logic rready,
    input logic [6:0] rid, input logic rlast, input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic [6:0] awid, output logic [7:0] awlen, output logic [2:0] awsize,
    output logic [1:0] awburst, output logic wvalid, input logic wready,
    output logic [255:0] wdata, output logic [31:0] wstrb, output logic wlast,
    input logic bvalid, output logic bready, input logic [6:0] bid, input logic [1:0] bresp
);
    typedef struct packed {
        logic read_ddr;
        logic [32:0] address;
        logic [4:0] count;
        logic [127:0] data;
    } chunk_request;
    chunk_request host_request, incoming, active_request;
    logic [128:0] host_response, memory_response;
    logic req_ready, mem_req_valid, mem_req_ready, mem_reply_valid, mem_reply_ready;
    logic reply_valid, reply_ready;
    typedef enum logic [3:0] {IDLE,ADMIT_END,ADMIT_CHECK,PREPARE,HOST_READ,HOST_DATA,MEM_SEND,MEM_WAIT,
                              HOST_WRITE,ADVANCE,FENCE,COMPLETE} host_state_t;
    host_state_t hstate;
    logic [32:0] ddr_addr;
    logic [31:0] remaining;
    logic drained;
    logic [127:0] ingress;
    logic [5:0] ddr_room;
    logic [4:0] host_room;
    logic [4:0] chunk_size;
    logic [4:0] active_chunk;
    logic last_chunk;
    assign ddr_room = 6'd32 - {1'b0,ddr_addr[4:0]};
    // Staying in one aligned 16-byte window also stays within one PCIe read
    // completion boundary and one 4 KiB page for the native GTS requester.
    assign host_room = 5'd16 - {1'b0,host_addr[3:0]};
    always_comb begin
        chunk_size = remaining >= 16 ? 5'd16 : remaining[4:0];
        if (ddr_room < 6'(chunk_size)) chunk_size = ddr_room[4:0];
        if (host_room < chunk_size) chunk_size = host_room;
    end
    assign host_bytes = active_chunk;
    assign host_wr_keep = 16'hffff >> (5'd16 - active_chunk);
    assign host_request = '{done_to_host, ddr_addr, active_chunk, ingress};
    packet_cdc #(.CMD_BITS($bits(chunk_request)),.COMPLETION_BITS(129)) crossing (
        .host_clk,.codec_clk(memory_clk),.flush_async(flush_async || memory_reset),
        .host_active,.codec_active(memory_active),
        .host_submit_valid(host_active && hstate==MEM_SEND),.host_submit_ready(req_ready),
        .host_submit_data(host_request),.codec_submit_valid(mem_req_valid),
        .codec_submit_ready(mem_req_ready),.codec_submit_data(incoming),
        .codec_done_valid(mem_reply_valid),.codec_done_ready(mem_reply_ready),
        .codec_done_data(memory_response),.host_done_valid(reply_valid),
        .host_done_ready(reply_ready),.host_done_data(host_response)
    );

    logic [2:0] admission_error;
    logic stale_session;
    logic [31:0] admitted_host_capacity, admitted_ddr_capacity;
    (* preserve, dont_retime *) logic [32:0] host_lower_end;
    (* preserve, dont_retime *) logic [33:0] ddr_end;
    logic capacity_error;
    // Exclusive end equal to exactly one past the aperture is valid.
    // A 32-bit length can only overflow the host address by carrying into an
    // all-ones upper word. The low end must also be nonzero to exceed 2^64.
    wire host_overflow = host_lower_end[32] && (&host_addr[63:32]) && (|host_lower_end[31:0]);
    always_comb begin
        admission_error=0;
        if (stale_session) admission_error=1;
        else if (drained) admission_error=2;
        else if (capacity_error || host_overflow || (ddr_end[33] && |ddr_end[32:0]))
            admission_error=3;
        else if (done_eos!=(remaining==0)) admission_error=4;
    end
    assign cmd_ready=host_active && requester_ready && !recovery_required && hstate==IDLE;
    assign host_rd_valid=host_active && hstate==HOST_READ;
    assign host_rsp_ready=host_active && hstate==HOST_DATA;
    assign host_wr_valid=host_active && hstate==HOST_WRITE;
    assign fence_valid=host_active && hstate==FENCE;
    assign reply_ready=host_active && hstate==MEM_WAIT;
    assign done_valid=host_active && hstate==COMPLETE;
    wire chunk_retired=(host_wr_valid && host_wr_ready) ||
                       (reply_ready && reply_valid && !host_response[128] && !done_to_host);

    always_ff @(posedge host_clk) begin
        if (!host_active) begin
            hstate<=IDLE; drained<=0; recovery_required<=0;
        end else begin
            case (hstate)
                IDLE: if (cmd_valid && cmd_ready) begin
                    done_session<=cmd_session; done_sequence<=cmd_sequence;
                    done_pts<=cmd_pts; done_length<=0; done_to_host<=cmd_to_host; done_eos<=cmd_eos;
                    stale_session<=cmd_session!=session_id;
                    admitted_host_capacity<=host_capacity;
                    admitted_ddr_capacity<=ddr_capacity;
                    host_addr<=cmd_host_addr;
                    ddr_addr<=cmd_ddr_addr; remaining<=cmd_length;
                    hstate<=ADMIT_END;
                end
                ADMIT_END: begin
                    host_lower_end<={1'b0,host_addr[31:0]}+33'(remaining);
                    ddr_end<={1'b0,ddr_addr}+34'(remaining);
                    capacity_error<=remaining>admitted_host_capacity || remaining>admitted_ddr_capacity;
                    hstate<=ADMIT_CHECK;
                end
                ADMIT_CHECK: begin
                    done_status<=admission_error;
                    if (admission_error!=0 || done_eos) hstate<=COMPLETE;
                    else hstate<=PREPARE;
                end
                PREPARE: begin
                    active_chunk<=chunk_size;
                    last_chunk<=remaining==32'(chunk_size);
                    hstate<=done_to_host ? MEM_SEND : HOST_READ;
                end
                HOST_READ: if (host_rd_ready) hstate<=HOST_DATA;
                HOST_DATA: if (host_rsp_valid) begin
                    if (host_rsp_error) begin
                        done_status<=5; recovery_required<=1; hstate<=COMPLETE;
                    end else begin ingress<=host_rsp_data; hstate<=MEM_SEND; end
                end
                MEM_SEND: if (req_ready) hstate<=MEM_WAIT;
                MEM_WAIT: if (reply_valid) begin
                    if (host_response[128]) begin
                        done_status<=6; recovery_required<=1;
                        // Fence even a partial stream of previously posted writes.
                        hstate<=done_to_host && done_length!=0 ? FENCE : COMPLETE;
                    end else if (done_to_host) begin host_wr_data<=host_response[127:0]; hstate<=HOST_WRITE; end
                end
                ADVANCE: begin
                    done_length<=done_length+32'(active_chunk);
                    if(last_chunk) hstate<=done_to_host ? FENCE : COMPLETE;
                    else begin
                        host_addr<=host_addr+64'(active_chunk);
                        ddr_addr<=ddr_addr+33'(active_chunk);
                        remaining<=remaining-32'(active_chunk);
                        hstate<=PREPARE;
                    end
                end
                FENCE: if (fence_ack) begin
                    if (fence_error) begin done_status<=5; recovery_required<=1; end
                    hstate<=COMPLETE;
                end
                COMPLETE: if (done_ready) begin
                    if (done_eos && done_status==0) drained<=1;
                    hstate<=IDLE;
                end
                default: ;
            endcase
            if (chunk_retired) hstate<=ADVANCE;
        end
    end

    typedef enum logic [2:0] {M_IDLE,M_READ,M_DATA,M_WRITE,M_B,M_REPLY,M_DRAIN_R} memory_state_t;
    memory_state_t mstate;
    logic aw_sent, w_sent, orphan;
    assign memory_idle=mstate==M_IDLE;
    assign mem_req_ready=memory_active && memory_ready && mstate==M_IDLE;
    assign mem_reply_valid=memory_active && !orphan && mstate==M_REPLY;
    assign arvalid=mstate==M_READ; assign rready=mstate==M_DATA || mstate==M_DRAIN_R;
    assign awvalid=mstate==M_WRITE && !aw_sent;
    assign wvalid=mstate==M_WRITE && !w_sent;
    assign bready=mstate==M_B;
    assign araddr={active_request.address[32:5],5'b0}; assign awaddr=araddr;
    assign arid=0; assign awid=0; assign arlen=0; assign awlen=0;
    assign arsize=3'd5; assign awsize=3'd5;
    assign arburst=2'b01; assign awburst=2'b01; assign wlast=1;
    wire [7:0] lane_shift={active_request.address[4:0],3'b0};
    assign wdata={128'b0,active_request.data} << lane_shift;
    assign wstrb=(32'hffff_ffff >> (6'd32-6'(active_request.count))) << active_request.address[4:0];

    // A soft flush discards the command's mailbox epoch. Any AXI operation
    // already started finishes its handshake before this master accepts new work.
    // memory_reset is a separate reset shared with the AXI interconnect/controller.
    always_ff @(posedge memory_clk) begin
        if (memory_reset) begin mstate<=M_IDLE; orphan<=0; end
        else begin
            if (!memory_active && mstate!=M_IDLE) orphan<=1;
            case (mstate)
                M_IDLE: if (mem_req_valid && mem_req_ready) begin
                    active_request<=incoming; orphan<=0; aw_sent<=0; w_sent<=0;
                    mstate<=incoming.read_ddr ? M_READ : M_WRITE;
                end
                M_READ: if (arready) mstate<=M_DATA;
                M_DATA: if (rvalid) begin
                    memory_response<={rresp!=0 || rid!=0 || !rlast,128'(rdata>>lane_shift)};
                    mstate<=rlast ? M_REPLY : M_DRAIN_R;
                end
                M_DRAIN_R: if (rvalid && rlast) mstate<=M_REPLY;
                M_WRITE: begin
                    if (awready) aw_sent<=1;
                    if (wready) w_sent<=1;
                    if ((aw_sent || awready) && (w_sent || wready)) mstate<=M_B;
                end
                M_B: if (bvalid) begin memory_response<={bresp!=0 || bid!=0,128'b0}; mstate<=M_REPLY; end
                M_REPLY: if (!memory_active || orphan || mem_reply_ready) mstate<=M_IDLE;
                default: mstate<=M_IDLE;
            endcase
        end
    end
endmodule
