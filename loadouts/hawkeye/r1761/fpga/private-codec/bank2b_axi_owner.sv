package p4v2_bank2b_axi;
    typedef struct packed {
        logic valid;
        logic [32:0] addr;
        logic [6:0] id;
        logic [7:0] len;
        logic [2:0] size;
        logic [1:0] burst;
        logic lock;
        logic [3:0] qos;
        logic [2:0] prot;
        logic [13:0] user_bits;
    } address_t;
    typedef struct packed {
        address_t ar, aw;
        logic rready, wvalid, wlast, bready;
        logic [255:0] wdata;
        logic [31:0] wstrb;
    } request_t;
    typedef struct packed {
        logic arready, awready, wready, rvalid, rlast, bvalid;
        logic [1:0] rresp, bresp;
        logic [6:0] rid, bid;
        logic [255:0] rdata;
    } response_t;
endpackage

// Exclusive memory phases for the first integration. All control signals are
// in the EMIF user clock domain. A client asserts quiesced only after seeing
// its quiesce request and completing all outstanding work, including its CDC.
module p4v2_bank2b_axi_owner (
    input logic memory_clk, memory_reset,
    input logic request_dma,
    input logic codec_quiesced, dma_quiesced,
    output logic codec_quiesce, dma_quiesce, dma_active,
    input p4v2_bank2b_axi::request_t codec_request, dma_request,
    output p4v2_bank2b_axi::response_t codec_response, dma_response,
    output p4v2_bank2b_axi::request_t memory_request,
    input p4v2_bank2b_axi::response_t memory_response
);
    wire request_matches_owner=request_dma==dma_active;
    assign codec_quiesce=dma_active || !request_matches_owner || memory_reset;
    assign dma_quiesce=!dma_active || !request_matches_owner || memory_reset;
    assign memory_request=memory_reset ? '0 : dma_active ? dma_request : codec_request;
    assign codec_response=memory_reset || dma_active ? '0 : memory_response;
    assign dma_response=memory_reset || !dma_active ? '0 : memory_response;

    always_ff @(posedge memory_clk) begin
        if (memory_reset) dma_active<=0;
        else if (!request_matches_owner && (dma_active ? dma_quiesced : codec_quiesced))
            dma_active<=request_dma;
    end
endmodule
