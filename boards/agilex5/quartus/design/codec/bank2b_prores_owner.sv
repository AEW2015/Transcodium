// Exclusive stage-mode ownership at calibrated Bank 2B. Client lifecycle
// acknowledgements include unissued CDC work. The AXI ledger independently
// fences accepted physical transactions and stalled offers across the handoff.
module bank2b_prores_owner (
    input logic memory_clk, memory_reset, codec_clk, codec_reset,
    input logic dma_mode_requested, dma_memory_idle, prores_memory_idle,
    output logic prores_quiesce, dma_active, dma_accepting,
    output logic physical_idle, protocol_fault,
    input bank2b_axi::request_t prores_request, dma_request,
    output bank2b_axi::response_t prores_response, dma_response,
    output bank2b_axi::request_t memory_request,
    input bank2b_axi::response_t memory_response
);
    logic desired_dma, target_dma, dma_stop, prores_stop;
    logic permit_in_memory, prores_permit, codec_resumed, codec_frozen_idle;
    logic resumed_in_memory, frozen_idle_in_memory, prores_rearmed;

    packet_cdc_sync request_to_memory (
        .clk(memory_clk),.rst(memory_reset),.async_bit(dma_mode_requested),.synced_bit(desired_dma)
    );
    packet_cdc_sync permit_to_codec (
        .clk(codec_clk),.rst(codec_reset),.async_bit(permit_in_memory),
        .synced_bit(prores_permit)
    );
    assign prores_quiesce=codec_reset || !prores_permit;
    always_ff @(posedge codec_clk) begin
        if(codec_reset) begin
            codec_resumed<=0;
            codec_frozen_idle<=0;
        end else begin
            codec_resumed<=!prores_quiesce;
            codec_frozen_idle<=prores_quiesce && prores_memory_idle;
        end
    end
    packet_cdc_sync resume_to_memory (
        .clk(memory_clk),.rst(memory_reset),.async_bit(codec_resumed),.synced_bit(resumed_in_memory)
    );
    packet_cdc_sync freeze_to_memory (
        .clk(memory_clk),.rst(memory_reset),.async_bit(codec_frozen_idle),.synced_bit(frozen_idle_in_memory)
    );

    // Once started, finish this ownership transition even if the requested
    // mode changes. Before a fresh drain, observe a new codec resume and
    // retirement of the old freeze acknowledgement.
    always_ff @(posedge memory_clk) begin
        if(memory_reset) begin
            target_dma<=0;
            prores_rearmed<=0;
            permit_in_memory<=0;
        end else begin
            permit_in_memory<=!prores_stop && !protocol_fault;
            if(dma_active) prores_rearmed<=0;
            else if(resumed_in_memory && !frozen_idle_in_memory) prores_rearmed<=1;
            if(!protocol_fault && target_dma==dma_active && (dma_active || prores_rearmed))
                target_dma<=desired_dma;
        end
    end

    logic [2:0] reads[4];
    logic [4:0] writes[4];
    logic signed [5:0] aw_minus_wlast;
    logic partial_w;
    wire ar_fire=memory_request.ar.valid && memory_response.arready;
    wire aw_fire=memory_request.aw.valid && memory_response.awready;
    wire w_fire=memory_request.wvalid && memory_response.wready;
    wire wlast_fire=w_fire && memory_request.wlast;
    wire r_fire=memory_response.rvalid && memory_request.rready;
    wire b_fire=memory_response.bvalid && memory_request.bready;
    wire [3:0] read_ids=dma_active ? 4'b0001 : 4'b0111;
    wire [3:0] write_ids=dma_active ? 4'b0001 : 4'b1011;
    wire legal_ar=memory_request.ar.id[6:2]==0 && read_ids[memory_request.ar.id[1:0]];
    wire legal_aw=memory_request.aw.id[6:2]==0 && write_ids[memory_request.aw.id[1:0]];
    wire legal_r=memory_response.rid[6:2]==0 && read_ids[memory_response.rid[1:0]] &&
                 reads[memory_response.rid[1:0]]!=0;
    wire legal_b=memory_response.bid[6:2]==0 && write_ids[memory_response.bid[1:0]] &&
                 writes[memory_response.bid[1:0]]!=0;
    logic [3:0] read_debt, write_debt, read_overflow, write_overflow;
    for(genvar id=0;id<4;id++) begin : obligations
        wire new_read=ar_fire && legal_ar && memory_request.ar.id==7'(id);
        wire new_write=aw_fire && legal_aw && memory_request.aw.id==7'(id);
        wire end_read=r_fire && legal_r && memory_response.rlast && memory_response.rid==7'(id);
        wire end_write=b_fire && legal_b && memory_response.bid==7'(id);
        assign read_debt[id]=reads[id]!=0;
        assign write_debt[id]=writes[id]!=0;
        assign read_overflow[id]=new_read && !end_read && (&reads[id]);
        assign write_overflow[id]=new_write && !end_write && (&writes[id]);
        always_ff @(posedge memory_clk) begin
            if(memory_reset) begin
                reads[id]<=0;
                writes[id]<=0;
            end else begin
                case ({new_read,end_read})
                    2'b10: if(!read_overflow[id]) reads[id]<=reads[id]+1'b1;
                    2'b01: reads[id]<=reads[id]-1'b1;
                    default: ;
                endcase
                case ({new_write,end_write})
                    2'b10: if(!write_overflow[id]) writes[id]<=writes[id]+1'b1;
                    2'b01: writes[id]<=writes[id]-1'b1;
                    default: ;
                endcase
            end
        end
    end
    wire aw_gap_full=aw_minus_wlast==6'sd31;
    wire w_gap_full=aw_minus_wlast==-6'sd31;
    always_ff @(posedge memory_clk) begin
        if(memory_reset) begin
            aw_minus_wlast<=0;
            partial_w<=0;
            protocol_fault<=0;
        end else begin
            if(w_fire) partial_w<=!memory_request.wlast;
            case ({aw_fire,wlast_fire})
                2'b10: if(!aw_gap_full) aw_minus_wlast<=aw_minus_wlast+6'sd1;
                2'b01: if(!w_gap_full) aw_minus_wlast<=aw_minus_wlast-6'sd1;
                default: ;
            endcase
            if((ar_fire && !legal_ar) || (aw_fire && !legal_aw) ||
               (memory_response.rvalid && !legal_r) || (memory_response.bvalid && !legal_b) ||
               (|read_overflow) || (|write_overflow) ||
               (aw_fire && !wlast_fire && aw_gap_full) || (wlast_fire && !aw_fire && w_gap_full))
                protocol_fault<=1;
        end
    end

    assign physical_idle=!memory_reset && read_debt==0 && write_debt==0 &&
                         aw_minus_wlast==0 && !partial_w &&
                         !memory_request.ar.valid && !memory_request.aw.valid && !memory_request.wvalid &&
                         !memory_response.rvalid && !memory_response.bvalid;
    assign dma_accepting=desired_dma && dma_active && !dma_stop && !protocol_fault;

    bank2b_axi_owner arbiter (
        .memory_clk,.memory_reset,.request_dma(target_dma),
        .codec_quiesced(physical_idle && !protocol_fault && frozen_idle_in_memory && !resumed_in_memory),
        .dma_quiesced(physical_idle && !protocol_fault && dma_memory_idle),
        .codec_quiesce(prores_stop),.dma_quiesce(dma_stop),.dma_active,
        .codec_request(prores_request),.codec_response(prores_response),.dma_request,.dma_response,
        .memory_request,.memory_response
    );
endmodule
