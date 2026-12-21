module p4v2_concurrent_native_d2h (
    input logic codec_clk, memory_clk, pld_clk, reset,
    input logic submit_valid, submit_slot,
    input logic [31:0] submit_lease,
    input logic [16:0] submit_bytes,
    input logic [63:0] submit_host_addr,
    input logic [31:0] submit_host_capacity,
    output logic submit_ready, recovery_required,
    input logic result_ready,
    output logic result_valid,
    output logic [7:0] result_status,

    output logic reader_submit,
    input logic reader_submit_ready,
    input logic reader_done, reader_done_slot,
    input logic [31:0] reader_done_lease,
    input logic [16:0] reader_done_bytes,
    input logic [7:0] reader_done_status,
    output logic reader_accept,
    input logic reader_data_valid, reader_data_last,
    input logic [5:0] reader_data_count,
    input logic [255:0] reader_data,
    output logic reader_data_ready,

    input logic permitted,
    input logic [15:0] requester_id,
    input logic posted_credit, nonposted_credit,
    output logic take_posted, take_nonposted,
    output logic requester_idle, requester_quarantine,
    output logic native_fence_ack,
    output logic tx_valid, tx_last,
    output logic [15:0] tx_keep,
    output logic [127:0] tx_data,
    input logic tx_ready, rx_valid, rx_last,
    input logic [15:0] rx_keep,
    input logic [127:0] rx_data,
    output logic rx_ready
);
    typedef struct packed {
        logic slot;
        logic [31:0] lease;
        logic [16:0] bytes;
        logic [63:0] host_addr;
    } command_t;
    typedef struct packed {
        logic slot;
        logic [31:0] lease;
        logic [16:0] bytes;
        logic [7:0] status;
    } receipt_t;
    localparam logic [7:0] BAD_CONTEXT=8'he5, BAD_STREAM=8'heb, BAD_FENCE=8'hec;
    logic codec_reset, memory_reset, pld_reset;
    logic codec_active, pld_active, mailbox_ready, pld_command_valid, pld_command_ready;
    logic pld_done_valid, pld_done_ready, host_done_valid;
    logic active, active_slot, codec_fault, terminal_matches;
    logic [31:0] active_lease;
    logic [16:0] active_bytes;
    command_t pld_command;
    receipt_t pld_receipt, host_receipt;
    logic reader_failed, pld_reader_failed;

    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) codec_sync
        (.clk(codec_clk),.reset_in(reset),.reset_out(codec_reset));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) memory_sync
        (.clk(memory_clk),.reset_in(reset),.reset_out(memory_reset));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) pld_sync
        (.clk(pld_clk),.reset_in(reset),.reset_out(pld_reset));

    wire [64:0] host_end={1'b0,submit_host_addr}+65'(submit_bytes);
    wire range_ok=submit_bytes!=0 && submit_bytes<=17'd65536 &&
                  32'(submit_bytes)<=submit_host_capacity && !(host_end[64] && |host_end[63:0]);
    assign submit_ready=codec_active && !codec_reset && !active && !codec_fault && range_ok &&
                        mailbox_ready && reader_submit_ready;
    assign reader_submit=submit_valid && submit_ready;
    assign terminal_matches=active && host_receipt.slot==active_slot && host_receipt.lease==active_lease &&
                            reader_done_slot==active_slot && reader_done_lease==active_lease &&
                            reader_done_bytes==active_bytes && host_receipt.bytes==active_bytes;
    assign reader_failed=reader_done && reader_done_status!=0;
    assign result_valid=active && host_done_valid && !codec_fault && (reader_done || host_receipt.status!=0);
    assign result_status=reader_failed ? reader_done_status : host_receipt.status!=0 ? host_receipt.status :
                         !terminal_matches ? BAD_CONTEXT : 8'd0;
    assign reader_accept=result_valid && result_ready && result_status==0;
    assign recovery_required=codec_fault;

    always_ff @(posedge codec_clk) begin
        if (codec_reset) begin
            active<=0;
            codec_fault<=0;
        end else begin
            if (reader_submit) begin
                active<=1;
                active_slot<=submit_slot;
                active_lease<=submit_lease;
                active_bytes<=submit_bytes;
            end
            if (result_valid && result_ready) begin
                active<=0;
                if (result_status!=0) codec_fault<=1;
            end
        end
    end

    p4v2_packet_cdc #(.CMD_BITS($bits(command_t)),.COMPLETION_BITS($bits(receipt_t))) control (
        .host_clk(codec_clk),.codec_clk(pld_clk),.flush_async(reset),
        .host_active(codec_active),.codec_active(pld_active),
        .host_submit_valid(reader_submit),.host_submit_ready(mailbox_ready),
        .host_submit_data({submit_slot,submit_lease,submit_bytes,submit_host_addr}),
        .codec_submit_valid(pld_command_valid),.codec_submit_ready(pld_command_ready),
        .codec_submit_data(pld_command),.codec_done_valid(pld_done_valid),
        .codec_done_ready(pld_done_ready),.codec_done_data(pld_receipt),
        .host_done_valid(host_done_valid),.host_done_ready(result_valid && result_ready),
        .host_done_data(host_receipt)
    );
    p4v2_packet_cdc_sync read_failed_to_pld
        (.clk(pld_clk),.rst(pld_reset),.async_bit(reader_failed),.synced_bit(pld_reader_failed));

    logic fifo_valid, fifo_pop, fifo_last;
    logic [5:0] fifo_count;
    logic [255:0] fifo_data;
    p4v2_native_stream_async_fifo #(.WIDTH(263),.DEPTH(8)) read_stream (
        .w_clk(memory_clk),.w_reset_n(!memory_reset),.w_valid(reader_data_valid),
        .w_ready(reader_data_ready),.w_data({reader_data_last,reader_data_count,reader_data}),
        .w_credits(),.w_all_returned(),.r_clk(pld_clk),.r_reset_n(!pld_reset),
        .r_valid(fifo_valid),.r_ready(fifo_pop),.r_data({fifo_last,fifo_count,fifo_data}),.r_available()
    );

    typedef enum logic [2:0] {IDLE, LOAD, WRITE, FENCE, REPORT, FAILED} state_t;
    state_t state;
    logic [63:0] host_addr;
    logic [16:0] remaining_bytes;
    logic [255:0] row;
    logic [5:0] row_bytes;
    logic [4:0] row_offset, chunk_bytes;
    logic posted_any, row_invalid;
    logic host_wr_ready, host_wr_valid, fence_valid, fence_error;
    logic [127:0] host_wr_data;
    logic [15:0] host_wr_keep;
    wire [4:0] host_room=5'd16-{1'b0,host_addr[3:0]};
    assign chunk_bytes=row_bytes < 6'(host_room) ? row_bytes[4:0] : host_room;
    assign host_wr_data=128'(row >> {row_offset,3'b0});
    assign host_wr_keep=16'hffff >> (5'd16-chunk_bytes);
    assign row_invalid=fifo_count==0 || fifo_count>32 || 17'(fifo_count)>remaining_bytes ||
                       fifo_last!=(17'(fifo_count)==remaining_bytes) || (!fifo_last && fifo_count!=32);
    assign fifo_pop=state==LOAD && !pld_reader_failed;
    assign host_wr_valid=state==WRITE;
    assign fence_valid=state==FENCE;
    assign pld_command_ready=state==IDLE && pld_active && permitted && requester_idle;
    assign pld_done_valid=state==REPORT;

    always_ff @(posedge pld_clk) begin
        if (pld_reset) state<=IDLE;
        else case (state)
            IDLE: if (pld_command_valid && pld_command_ready) begin
                host_addr<=pld_command.host_addr;
                remaining_bytes<=pld_command.bytes;
                pld_receipt<='{pld_command.slot,pld_command.lease,pld_command.bytes,8'd0};
                posted_any<=0;
                state<=LOAD;
            end
            LOAD: if (pld_reader_failed || (fifo_valid && row_invalid)) begin
                pld_receipt.status<=BAD_STREAM;
                state<=posted_any ? FENCE : REPORT;
            end else if (fifo_valid) begin
                row<=fifo_data;
                row_bytes<=fifo_count;
                row_offset<=0;
                state<=WRITE;
            end
            WRITE: if (host_wr_ready) begin
                posted_any<=1;
                host_addr<=host_addr+64'(chunk_bytes);
                remaining_bytes<=remaining_bytes-17'(chunk_bytes);
                row_bytes<=row_bytes-6'(chunk_bytes);
                row_offset<=row_offset+chunk_bytes;
                if (pld_reader_failed) begin
                    pld_receipt.status<=BAD_STREAM;
                    state<=FENCE;
                end else if (row_bytes==6'(chunk_bytes)) state<=remaining_bytes==17'(chunk_bytes) ? FENCE : LOAD;
            end
            FENCE: if (native_fence_ack) begin
                if (fence_error) pld_receipt.status<=BAD_FENCE;
                state<=REPORT;
            end
            REPORT: if (pld_done_ready) state<=pld_receipt.status==0 ? IDLE : FAILED;
            default: ;
        endcase
    end

    p4v2_gts_ddr_requester native_requester (
        .clk(pld_clk),.rst(pld_reset),.permitted,.client_active(pld_active),
        .requester_idle,.quarantine_fault(requester_quarantine),.requester_id,
        .posted_credit,.nonposted_credit,.take_posted,.take_nonposted,
        .host_rd_valid(1'b0),.host_rd_ready(),.host_addr,.host_bytes(chunk_bytes),
        .host_rsp_valid(),.host_rsp_error(),.host_rsp_ready(1'b0),.host_rsp_data(),
        .host_wr_valid,.host_wr_ready,.host_wr_data,.host_wr_keep,
        .fence_valid,.fence_ack(native_fence_ack),.fence_error,
        .tx_valid,.tx_last,.tx_ready,.tx_data,.tx_keep,.rx_valid,.rx_last,.rx_ready,.rx_data,.rx_keep
    );
endmodule
