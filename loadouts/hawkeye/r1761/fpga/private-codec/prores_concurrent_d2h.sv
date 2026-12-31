// Isolated read-only lease consumer. Codec AW/W/B always keep their normal
// port. The only additional request source is a single read on ID 4.
module p4v2_prores_concurrent_d2h (
    input logic clk, memory_clk, rst,
    input logic commit_valid, commit_slot,
    input logic [31:0] commit_lease,
    input logic [23:0] commit_offset,
    input logic [16:0] commit_bytes,
    input logic [1:0] output_leases,
    output logic release_valid, release_slot,
    output logic [31:0] release_lease,
    input logic d2h_submit_valid, d2h_submit_slot,
    input logic [31:0] d2h_submit_lease,
    output logic d2h_submit_ready, d2h_recovery_required,
    output logic d2h_done_valid, d2h_done_slot,
    output logic [31:0] d2h_done_lease,
    output logic [16:0] d2h_done_bytes,
    output logic [7:0] d2h_done_status,
    input logic d2h_done_ready,
    output logic d2h_data_valid, d2h_data_last,
    output logic [5:0] d2h_data_count,
    output logic [255:0] d2h_data,
    input logic d2h_data_ready,
    input p4v2_bank2b_axi::request_t codec_request,
    output p4v2_bank2b_axi::response_t codec_response,
    output p4v2_bank2b_axi::request_t memory_request,
    input p4v2_bank2b_axi::response_t memory_response
);
    localparam logic [7:0] BAD_CONTEXT=8'he5, BAD_READ=8'heb;
    localparam logic [6:0] D2H_ID=7'd4;
    logic codec_rst,memory_rst,host_active,mem_active;
    logic host_submit,host_can_submit,host_return,mem_submit,mem_can_submit,mem_return,mem_can_return;
    logic [73:0] command;
    logic [57:0] response,result;
    logic [1:0] committed;
    logic [31:0] lease[2];
    logic [23:0] offset[2];
    logic [16:0] bytes[2];
    logic active,active_slot,context_fault,matching_result,commit_range;
    logic [31:0] active_lease;
    logic select_d2h,hold_ar,held_d2h,prefer_d2h,reader_owns_r,valid_rid;
    logic d2h_arvalid,d2h_arready,d2h_rvalid,d2h_rready,port_fault,host_port_fault;
    logic [32:0] d2h_araddr;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) codec_reset(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) memory_reset(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    p4v2_packet_cdc_sync sync_port_fault(.clk,.rst(codec_rst),.async_bit(port_fault),.synced_bit(host_port_fault));

    // The outer codec first publishes the range after its final AXI B. A
    // reader can match only that precise slot and generation.
    assign commit_range = commit_lease != 0 && commit_bytes != 0 && commit_bytes <= 17'h10000 &&
                          commit_offset[4:0] == 0 && commit_offset >= (commit_slot ? 24'hf40000 : 24'hb40000) &&
                          {1'b0,commit_offset} + 25'h10000 <= (commit_slot ? 25'h1000000 : 25'h0c00000);
    assign d2h_recovery_required = !codec_rst && (context_fault || host_port_fault);
    assign d2h_submit_ready = !codec_rst && host_active && host_can_submit && !active && !d2h_recovery_required &&
                             committed[d2h_submit_slot] && output_leases[d2h_submit_slot] &&
                             lease[d2h_submit_slot] == d2h_submit_lease;
    assign host_submit = d2h_submit_valid && d2h_submit_ready;
    assign matching_result = active && response[57:25] == {active_slot,active_lease} &&
                             committed[active_slot] && output_leases[active_slot] && lease[active_slot] == active_lease;
    assign d2h_done_valid = !codec_rst && host_return;
    assign d2h_done_slot = active_slot;
    assign d2h_done_lease = active_lease;
    assign d2h_done_status = !matching_result || host_port_fault ||
                             (response[7:0]==0 && response[24:8]!=bytes[active_slot]) ? BAD_CONTEXT : response[7:0];
    assign d2h_done_bytes = d2h_done_status==0 ? response[24:8] : 17'd0;
    // done_ready models retirement of the requester fence after all memory
    // read data has reached that requester. Failure holds the lease.
    assign release_valid = d2h_done_valid && d2h_done_ready && d2h_done_status == 0;
    assign release_slot = active_slot;
    assign release_lease = active_lease;

    always_ff @(posedge clk) begin
        if (codec_rst) begin
            committed <= 0;
            active <= 0;
            context_fault <= 0;
        end else begin
            if (commit_valid) begin
                if (!commit_range || committed[commit_slot] || !output_leases[commit_slot])
                    context_fault <= 1;
                else begin
                    committed[commit_slot] <= 1;
                    lease[commit_slot] <= commit_lease;
                    offset[commit_slot] <= commit_offset;
                    bytes[commit_slot] <= commit_bytes;
                end
            end
            if (host_submit) begin
                active <= 1;
                active_slot <= d2h_submit_slot;
                active_lease <= d2h_submit_lease;
            end
            if (d2h_done_valid && d2h_done_ready) active <= 0;
            if (d2h_done_valid && d2h_done_status != 0) context_fault <= 1;
            if (release_valid) committed[release_slot] <= 0;
        end
    end

    p4v2_packet_cdc #(.CMD_BITS(74),.COMPLETION_BITS(58)) request_mailbox (
        .host_clk(clk),.codec_clk(memory_clk),.flush_async(rst),.host_active,.codec_active(mem_active),
        .host_submit_valid(host_submit),.host_submit_ready(host_can_submit),
        .host_submit_data({d2h_submit_slot,d2h_submit_lease,offset[d2h_submit_slot],bytes[d2h_submit_slot]}),
        .codec_submit_valid(mem_submit),.codec_submit_ready(mem_can_submit),.codec_submit_data(command),
        .codec_done_valid(mem_return),.codec_done_ready(mem_can_return),.codec_done_data(result),
        .host_done_valid(host_return),.host_done_ready(d2h_done_ready),.host_done_data(response)
    );
    p4v2_prores_d2h_packet_read reader (
        .clk(memory_clk),.rst(memory_rst),
        .start_valid(mem_submit && mem_active),.start_ready(mem_can_submit),.command,
        .done_valid(mem_return),.done_ready(mem_can_return),.result,
        .arvalid(d2h_arvalid),.arready(d2h_arready),.araddr(d2h_araddr),
        .rvalid(d2h_rvalid),.rready(d2h_rready),.rlast(memory_response.rlast),
        .rresp(memory_response.rresp),.rdata(memory_response.rdata),.owns_read(reader_owns_r),
        .data_valid(d2h_data_valid),.data_ready(d2h_data_ready),.data_last(d2h_data_last),
        .data_count(d2h_data_count),.data(d2h_data)
    );

    // AR has one physical lane. Lock the advertised owner across stalls and
    // rotate only after a real accept. R uses the original request ID.
    assign select_d2h = hold_ar ? held_d2h :
                        d2h_arvalid && (!codec_request.ar.valid || prefer_d2h);
    assign valid_rid = memory_response.rid inside {7'd0,7'd2,D2H_ID};
    assign d2h_rvalid = !memory_rst && memory_response.rvalid && memory_response.rid == D2H_ID;
    assign d2h_arready = !memory_rst && select_d2h && memory_response.arready;
    always_comb begin
        memory_request = codec_request;
        codec_response = memory_response;
        if (select_d2h)
            memory_request.ar = {d2h_arvalid,d2h_araddr,D2H_ID,8'd0,3'd5,2'd1,1'b0,4'd0,3'd0,14'd0};
        memory_request.rready = valid_rid &&
                                (memory_response.rid == D2H_ID ? d2h_rready : codec_request.rready);
        codec_response.arready = !select_d2h && memory_response.arready;
        codec_response.rvalid = memory_response.rvalid && valid_rid && memory_response.rid != D2H_ID;
        if (memory_rst) begin
            memory_request = '0;
            codec_response = '0;
        end
    end
    always_ff @(posedge memory_clk) begin
        if (memory_rst) begin
            hold_ar <= 0;
            prefer_d2h <= 0;
            port_fault <= 0;
        end else begin
            if (memory_response.rvalid && (!valid_rid ||
                (memory_response.rid == D2H_ID && !reader_owns_r))) port_fault <= 1;
            if (memory_request.ar.valid && memory_response.arready) begin
                hold_ar <= 0;
                prefer_d2h <= !select_d2h;
            end else if (memory_request.ar.valid) begin
                hold_ar <= 1;
                held_d2h <= select_d2h;
            end
        end
    end
endmodule

module p4v2_prores_d2h_packet_read (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [73:0] command,
    output logic done_valid,
    input logic done_ready,
    output logic [57:0] result,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    input logic rvalid, rlast,
    input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic rready, owns_read,
    output logic data_valid, data_last,
    output logic [5:0] data_count,
    output logic [255:0] data,
    input logic data_ready
);
    localparam logic [32:0] PacketAperture=33'h102000000;
    localparam logic [7:0] BadRead=8'heb;
    typedef enum logic [1:0] {IDLE,ADDRESS,READING,REPORT} state_t;
    state_t state;
    logic [32:0] active_address;
    logic [32:0] identity;
    logic [16:0] total_bytes, remaining;
    logic fault, bad_response;
    assign start_ready = !rst && state==IDLE;
    assign done_valid = !rst && state==REPORT;
    assign result = {identity,fault ? 17'd0 : total_bytes,fault ? BadRead : 8'd0};
    assign arvalid = !rst && state==ADDRESS;
    assign araddr = active_address;
    assign owns_read = !rst && state==READING;
    assign bad_response = !rlast || rresp != 0;
    assign data_valid = owns_read && rvalid && !fault && !bad_response;
    assign data_last = remaining <= 17'd32;
    assign data_count = data_last ? remaining[5:0] : 6'd32;
    assign rready = owns_read && (fault || rvalid && bad_response || data_ready);
    always_comb begin
        data = 0;
        for (int i=0; i<32; i++) if (i<integer'(data_count)) data[i*8+:8] = rdata[i*8+:8];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            fault <= 0;
        end else case (state)
            IDLE: if (start_valid && start_ready) begin
                identity <= command[73:41];
                active_address <= PacketAperture + {9'd0,command[40:17]};
                remaining <= command[16:0];
                total_bytes <= command[16:0];
                fault <= 0;
                state <= ADDRESS;
            end
            ADDRESS: if (arvalid && arready) state <= READING;
            READING: if (rvalid && rready) begin
                if (bad_response) fault <= 1;
                if (rlast) begin
                    if (fault || bad_response || data_last) state <= REPORT;
                    else begin
                        remaining <= remaining - 17'd32;
                        active_address <= active_address + 33'd32;
                        state <= ADDRESS;
                    end
                end
            end
            REPORT: if (done_valid && done_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
