// Route complete native GTS packets. The BAR server consumes completion
// credits, while the DMA requester consumes posted and non-posted credits.
module gts_codec_dma_mux (
    input logic clk, rst,
    input logic dma_completion_expected,
    input logic [127:0] rx_data,
    input logic [15:0] rx_keep,
    input logic rx_valid, rx_last,
    output logic rx_ready,
    output logic [127:0] client_rx_data,
    output logic [15:0] client_rx_keep,
    output logic client_rx_last, bar_rx_valid, dma_rx_valid,
    input logic bar_rx_ready, dma_rx_ready,
    output logic discarded_completion,
    input logic [127:0] bar_tx_data, dma_tx_data,
    input logic [15:0] bar_tx_keep, dma_tx_keep,
    input logic bar_tx_valid, bar_tx_last, dma_tx_valid, dma_tx_last,
    output logic bar_tx_ready, dma_tx_ready,
    output logic [127:0] tx_data,
    output logic [15:0] tx_keep,
    output logic tx_valid, tx_last,
    input logic tx_ready
);
    typedef enum logic [1:0] {FIRST, BAR, DMA, DISCARD} rx_target_t;
    rx_target_t rx_owner, rx_target;
    always_comb begin
        rx_target=rx_owner;
        if (rx_owner==FIRST) begin
            if (rx_data[28:24]==5'b01010)
                rx_target=dma_completion_expected ? DMA : DISCARD;
            else rx_target=BAR;
        end
    end
    assign client_rx_data=rx_data;
    assign client_rx_keep=rx_keep;
    assign client_rx_last=rx_last;
    assign bar_rx_valid=!rst && rx_valid && rx_target==BAR;
    assign dma_rx_valid=!rst && rx_valid && rx_target==DMA;
    assign rx_ready=!rst && ((rx_target==BAR && bar_rx_ready) ||
                            (rx_target==DMA && dma_rx_ready) || rx_target==DISCARD);
    always_ff @(posedge clk) begin
        if (rst) begin
            rx_owner<=FIRST;
            discarded_completion<=0;
        end else if (rx_valid) begin
            if (rx_owner==FIRST && rx_target==DISCARD)
                discarded_completion<=1;
            if (rx_ready && rx_last) rx_owner<=FIRST;
            else rx_owner<=rx_target;
        end
    end

    logic tx_locked, tx_owner, prefer_dma;
    wire select_dma=tx_locked ? tx_owner : dma_tx_valid && (!bar_tx_valid || prefer_dma);
    assign tx_valid=!rst && (select_dma ? dma_tx_valid : bar_tx_valid);
    assign tx_last=select_dma ? dma_tx_last : bar_tx_last;
    assign tx_keep=select_dma ? dma_tx_keep : bar_tx_keep;
    assign tx_data=select_dma ? dma_tx_data : bar_tx_data;
    assign dma_tx_ready=!rst && tx_ready && select_dma;
    assign bar_tx_ready=!rst && tx_ready && !select_dma;
    always_ff @(posedge clk) begin
        if (rst) begin
            tx_locked<=0;
            prefer_dma<=0;
        end else if (tx_valid) begin
            if (tx_ready && tx_last) begin
                tx_locked<=0;
                prefer_dma<=!select_dma;
            end else begin
                tx_locked<=1;
                tx_owner<=select_dma;
            end
        end
    end
endmodule
