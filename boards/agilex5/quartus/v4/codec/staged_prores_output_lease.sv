// A published ProRes AV1 packet stays in its fixed DDR slot until the
// matching native D2H terminal confirms its PCIe visibility fence.
module staged_prores_output_lease (
    input logic host_clk, codec_clk, flush_async,
    input logic publish,
    input logic [23:0] publish_offset,
    input logic [16:0] publish_bytes,
    input logic [31:0] publish_session,
    output logic blocks_stage,
    output logic descriptor_allowed,
    input logic dma_submit, dma_to_host, dma_eos,
    input logic [23:0] dma_offset,
    input logic [31:0] dma_bytes, dma_session, dma_sequence,
    input logic dma_done, dma_done_to_host,
    input logic [2:0] dma_status,
    input logic [31:0] dma_done_bytes, dma_done_session, dma_done_sequence,
    output logic codec_release_valid,
    input logic codec_release_ready,
    output logic [23:0] codec_release_offset,
    input logic codec_release_done_valid, codec_release_done_ok,
    output logic codec_release_done_ready,
    output logic recovery_required
);
    typedef enum logic [2:0] {IDLE, PUBLISHED, READING, SEND_RELEASE, WAIT_RELEASE, FAILED} state_t;
    state_t state;
    logic host_active, codec_active, submit_ready, ack_valid, ack_ok;
    logic [23:0] offset;
    logic [16:0] length;
    logic [31:0] session, sequence_number;

    wire exact_descriptor=dma_to_host && !dma_eos && dma_offset==offset &&
                          dma_bytes==32'(length) && dma_session==session;
    wire exact_terminal=dma_done_to_host && dma_done_session==session &&
                        dma_done_sequence==sequence_number;
    wire valid_publication=publish_session!=0 && publish_bytes!=0 && publish_bytes<=17'd65536 &&
        publish_offset[4:0]==0 && ((publish_offset>=24'hb40000 && publish_offset<=24'hbf0000) ||
                                  (publish_offset>=24'hf40000 && publish_offset<=24'hff0000));
    assign blocks_stage=state!=IDLE;
    assign descriptor_allowed=state==IDLE || (state==PUBLISHED && exact_descriptor);
    assign recovery_required=state==FAILED;

    packet_cdc #(.CMD_BITS(24),.COMPLETION_BITS(1)) leases (
        .host_clk,.codec_clk,.flush_async,.host_active,.codec_active,
        .host_submit_valid(state==SEND_RELEASE),.host_submit_ready(submit_ready),.host_submit_data(offset),
        .codec_submit_valid(codec_release_valid),.codec_submit_ready(codec_release_ready),
        .codec_submit_data(codec_release_offset),.codec_done_valid(codec_release_done_valid && codec_active),
        .codec_done_ready(codec_release_done_ready),.codec_done_data(codec_release_done_ok),
        .host_done_valid(ack_valid),.host_done_ready(state==WAIT_RELEASE),.host_done_data(ack_ok)
    );

    always_ff @(posedge host_clk) begin
        if(!host_active) state<=IDLE;
        else if(publish && state!=IDLE) state<=FAILED;
        else case(state)
            IDLE: if(publish) begin
                offset<=publish_offset;
                length<=publish_bytes;
                session<=publish_session;
                state<=valid_publication ? PUBLISHED : FAILED;
            end
            PUBLISHED: if(dma_submit) begin
                if(exact_descriptor) begin
                    sequence_number<=dma_sequence;
                    state<=READING;
                end else state<=FAILED;
            end
            READING: if(dma_done) begin
                if(!exact_terminal) state<=FAILED;
                else if(dma_status==0 && dma_done_bytes==32'(length)) state<=SEND_RELEASE;
                else state<=PUBLISHED;
            end
            SEND_RELEASE: if(submit_ready) state<=WAIT_RELEASE;
            WAIT_RELEASE: if(ack_valid) state<=ack_ok ? IDLE : FAILED;
            default: state<=FAILED;
        endcase
    end
endmodule
