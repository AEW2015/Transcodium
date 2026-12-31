// Descriptor and completion mailboxes. Each snapshot remains stable until the
// opposite domain consumes it. A common asynchronous flush restarts both epochs.
module p4v2_packet_cdc #(
    parameter int CMD_BITS = 353,
    parameter int COMPLETION_BITS = 165
) (
    input logic host_clk, codec_clk, flush_async,
    output logic host_active, codec_active,
    input logic host_submit_valid,
    output logic host_submit_ready,
    input logic [CMD_BITS-1:0] host_submit_data,
    output logic codec_submit_valid,
    input logic codec_submit_ready,
    output logic [CMD_BITS-1:0] codec_submit_data,
    input logic codec_done_valid,
    output logic codec_done_ready,
    input logic [COMPLETION_BITS-1:0] codec_done_data,
    output logic host_done_valid,
    input logic host_done_ready,
    output logic [COMPLETION_BITS-1:0] host_done_data
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS" *)
    logic [2:0] host_reset_pipe, codec_reset_pipe;
    always_ff @(posedge host_clk or posedge flush_async)
        if (flush_async) host_reset_pipe <= '1;
        else host_reset_pipe <= {host_reset_pipe[1:0],1'b0};
    always_ff @(posedge codec_clk or posedge flush_async)
        if (flush_async) codec_reset_pipe <= '1;
        else codec_reset_pipe <= {codec_reset_pipe[1:0],1'b0};

    wire host_reset = host_reset_pipe[2];
    wire codec_reset = codec_reset_pipe[2];
    logic host_up_seen, codec_up_seen;
    p4v2_packet_cdc_sync host_up_receiver(codec_clk,codec_reset,!host_reset,host_up_seen);
    p4v2_packet_cdc_sync codec_up_receiver(host_clk,host_reset,!codec_reset,codec_up_seen);
    assign host_active = !host_reset && codec_up_seen;
    assign codec_active = !codec_reset && host_up_seen;

    p4v2_packet_cdc_mailbox #(.WIDTH(CMD_BITS)) submit (
        .src_clk(host_clk), .src_reset(host_reset), .src_active(host_active),
        .src_valid(host_submit_valid), .src_ready(host_submit_ready), .src_data(host_submit_data),
        .dst_clk(codec_clk), .dst_reset(codec_reset), .dst_active(codec_active),
        .dst_valid(codec_submit_valid), .dst_ready(codec_submit_ready), .dst_data(codec_submit_data)
    );
    p4v2_packet_cdc_mailbox #(.WIDTH(COMPLETION_BITS)) complete (
        .src_clk(codec_clk), .src_reset(codec_reset), .src_active(codec_active),
        .src_valid(codec_done_valid), .src_ready(codec_done_ready), .src_data(codec_done_data),
        .dst_clk(host_clk), .dst_reset(host_reset), .dst_active(host_active),
        .dst_valid(host_done_valid), .dst_ready(host_done_ready), .dst_data(host_done_data)
    );
endmodule

module p4v2_packet_cdc_sync (
    input logic clk, rst, async_bit,
    output logic synced_bit
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS" *)
    logic [2:0] sync_pipe;
    always_ff @(posedge clk)
        if (rst) sync_pipe <= '0;
        else sync_pipe <= {sync_pipe[1:0],async_bit};
    assign synced_bit = sync_pipe[2];
endmodule

module p4v2_packet_cdc_mailbox #(parameter int WIDTH=32) (
    input logic src_clk, src_reset, src_active, src_valid,
    output logic src_ready,
    input logic [WIDTH-1:0] src_data,
    input logic dst_clk, dst_reset, dst_active,
    output logic dst_valid,
    input logic dst_ready,
    output logic [WIDTH-1:0] dst_data
);
    logic request, acknowledge, request_seen, acknowledge_seen, pending;
    // The synchronized toggle controls capture of the entire held payload.
    (* preserve, altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION OFF" *)
    logic [WIDTH-1:0] src_payload, dst_payload;
    p4v2_packet_cdc_sync req_receiver(dst_clk,dst_reset,request,request_seen);
    p4v2_packet_cdc_sync ack_receiver(src_clk,src_reset,acknowledge,acknowledge_seen);
    assign src_ready = src_active && request == acknowledge_seen;
    assign dst_valid = dst_active && pending;
    assign dst_data = dst_payload;

    always_ff @(posedge src_clk) begin
        if (src_reset) request <= 0;
        else if (src_valid && src_ready) begin
            src_payload <= src_data;
            request <= !request;
        end
    end
    always_ff @(posedge dst_clk) begin
        if (dst_reset) begin
            pending <= 0;
            acknowledge <= 0;
        end else if (dst_valid && dst_ready) begin
            pending <= 0;
            acknowledge <= request_seen;
        end else if (dst_active && !pending && request_seen != acknowledge) begin
            dst_payload <= src_payload;
            pending <= 1;
        end
    end
endmodule
