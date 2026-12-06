// The ProRes ID set remains separate from the legacy HEVC and native GTS
// ID 0 bus. That legacy bus uses its existing exclusive pair of clients.
module bank2b_staged_codec_owner (
    input logic clk, codec_reset, memory_clk, memory_reset,
    input logic prefer_prores, dma_mode_requested,
    input logic hevc_idle, prores_idle, dma_memory_idle,
    output logic hevc_granted, prores_granted, prores_quiesce, dma_memory_active, protocol_fault,
    input bank2b_axi::request_t hevc_request, prores_request, dma_request,
    output bank2b_axi::response_t hevc_response, prores_response, dma_response,
    output bank2b_axi::request_t memory_request,
    input bank2b_axi::response_t memory_response
);
    bank2b_axi::request_t legacy_request;
    bank2b_axi::response_t legacy_response;
    logic dma_requested_codec, prefer_legacy, dma_requested_memory;
    logic hevc_idle_memory, hevc_ready_memory, legacy_active, legacy_accepting, inner_dma, hevc_stop;
    wire legacy_idle=(inner_dma ? dma_memory_idle : hevc_idle_memory) &&
                     !legacy_request.ar.valid && !legacy_request.aw.valid && !legacy_request.wvalid;

    packet_cdc_sync dma_to_codec(
        .clk,.rst(codec_reset),.async_bit(dma_mode_requested),.synced_bit(dma_requested_codec));
    packet_cdc_sync dma_to_memory(
        .clk(memory_clk),.rst(memory_reset),.async_bit(dma_mode_requested),.synced_bit(dma_requested_memory));
    packet_cdc_sync hevc_completion_to_memory(
        .clk(memory_clk),.rst(memory_reset),.async_bit(hevc_idle),.synced_bit(hevc_idle_memory));
    packet_cdc_sync hevc_grant_to_codec(
        .clk,.rst(codec_reset),.async_bit(hevc_ready_memory),.synced_bit(hevc_granted));

    always_ff @(posedge clk) begin
        if(codec_reset) prefer_legacy<=1;
        else prefer_legacy<=!prefer_prores || dma_requested_codec;
    end
    always_ff @(posedge memory_clk) begin
        if(memory_reset) begin
            hevc_ready_memory<=0;
            dma_memory_active<=0;
        end else begin
            hevc_ready_memory<=legacy_active && legacy_accepting && !hevc_stop;
            dma_memory_active<=legacy_active && inner_dma;
        end
    end
    assign prores_granted=!prores_quiesce;

    bank2b_axi_owner hevc_dma (
        .memory_clk,.memory_reset,.request_dma(dma_requested_memory && legacy_active && legacy_accepting),
        .codec_quiesced(hevc_idle_memory),.dma_quiesced(dma_memory_idle),
        .codec_quiesce(hevc_stop),.dma_quiesce(),.dma_active(inner_dma),
        .codec_request(hevc_request),.dma_request,.codec_response(hevc_response),.dma_response,
        .memory_request(legacy_request),.memory_response(legacy_response));

    bank2b_prores_owner prores_legacy (
        .memory_clk,.memory_reset,.codec_clk(clk),.codec_reset,
        .dma_mode_requested(prefer_legacy),.dma_memory_idle(legacy_idle),.prores_memory_idle(prores_idle),
        .prores_quiesce,.dma_active(legacy_active),.dma_accepting(legacy_accepting),.physical_idle(),.protocol_fault,
        .prores_request,.dma_request(legacy_request),.prores_response,.dma_response(legacy_response),
        .memory_request,.memory_response);
endmodule
