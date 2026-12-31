// Observe accepted DMA requests and their matched terminals in the PLD clock
// domain. A successful full transfer in the selected input window seals one AU.
module p4v2_staged_prores_ingress_seal (
    input logic clk, rst, registered_session,
    input logic [31:0] active_session,
    input logic dma_submit, dma_to_host, dual_packet,
    input logic [23:0] dma_ddr_offset,
    input logic [24:0] dma_input_bytes,
    input logic [31:0] dma_sequence, dma_session,
    input logic dma_done,
    input logic [2:0] dma_status,
    input logic [24:0] dma_done_bytes,
    input logic [31:0] dma_done_sequence, dma_done_session,
    output logic seal_valid,
    output logic [23:0] seal_bytes,
    output logic [31:0] seal_session,
    input logic seal_consume
);
    logic candidate, sealed;
    logic [24:0] candidate_bytes;
    logic [31:0] candidate_sequence, candidate_session;

    wire uploading=dma_submit && !dma_to_host;
    wire offset_valid = dma_ddr_offset == 0 || (dual_packet && dma_ddr_offset == 24'h400000);
    wire eligible=uploading && offset_valid && dma_session==active_session &&
                  dma_input_bytes>=25'd36 && dma_input_bytes<=(dual_packet ? 25'h03fff80 : 25'h0800000);
    wire exact_terminal=dma_done && dma_status==0 && dma_done_bytes==candidate_bytes &&
                        dma_done_sequence==candidate_sequence && dma_done_session==candidate_session &&
                        candidate_session==active_session;
    assign seal_valid=sealed && registered_session && seal_session==active_session && !uploading;

    always_ff @(posedge clk) begin
        if(rst || !registered_session || active_session==0) begin
            sealed<=0;
            candidate<=0;
        end else begin
            if(seal_consume || seal_session!=active_session) sealed<=0;
            if(candidate_session!=active_session) candidate<=0;
            if(dma_done) begin
                candidate<=0;
                if(candidate && exact_terminal) begin
                    sealed<=1;
                    seal_bytes<=candidate_bytes[23:0];
                    seal_session<=candidate_session;
                end
            end
            if(dma_submit) begin
                candidate<=eligible;
                if(uploading) sealed<=0;
                if(eligible) begin
                    candidate_bytes<=dma_input_bytes;
                    candidate_sequence<=dma_sequence;
                    candidate_session<=dma_session;
                end
            end
        end
    end
endmodule
