// Serialize staged BAR descriptors while the ProRes datapath and its AXI
// clients use their complete native lease, decode, scaling and AV1 pipeline.
module prores_gts_backend (
    input logic clk, memory_clk, rst, memory_ready, quiesce, stage_flush,
    output logic recovery_required, stage_backend_idle,
    input logic stage_command_valid, stage_input_is_prores,
    output logic stage_command_ready,
    input logic [23:0] stage_input_offset, stage_output_offset, stage_input_bytes,
    output logic stage_done_valid,
    input logic stage_done_ready,
    output logic [7:0] stage_done_status,
    output logic [16:0] stage_output_bytes,
    input logic codec_release_valid,
    output logic codec_release_ready,
    input logic [23:0] codec_release_offset,
    output logic codec_release_done_valid, codec_release_done_ok,
    input logic codec_release_done_ready,
    output bank2b_axi::request_t memory_request,
    input bank2b_axi::response_t memory_response
);
    localparam logic [7:0] BAD_DESCRIPTOR=8'hc0, BAD_CONTEXT=8'he5;
    logic engine_ready, engine_done, engine_done_ready, engine_fault, engine_idle;
    logic [7:0] engine_status;
    logic [16:0] engine_bytes;
    logic [23:0] engine_offset;
    logic [31:0] engine_lease;
    logic engine_slot;
    logic [1:0] output_leases;
    logic active, held, descriptor_rejected, context_fault, waiting_clear;
    logic active_slot;
    logic [31:0] next_lease, active_lease;
    logic [23:0] active_offset;
    wire valid_descriptor=stage_input_is_prores && stage_input_offset==0 &&
                          stage_input_bytes>=24'd36 && stage_input_bytes<=24'h800000;
    wire accepts=stage_command_valid && stage_command_ready;
    wire engine_command=stage_command_valid && !active && !held && !descriptor_rejected && !stage_flush &&
                        !recovery_required && valid_descriptor;
    wire exact_terminal=engine_slot==active_slot && engine_lease==active_lease && engine_offset==active_offset;
    wire release_fire=codec_release_valid && codec_release_ready;
    wire exact_release=held && active_offset==codec_release_offset && output_leases[active_slot];
    assign stage_command_ready=!active && !held && !descriptor_rejected && !stage_flush && !recovery_required &&
                               !quiesce && (!valid_descriptor || engine_ready);
    assign stage_backend_idle=engine_idle && !active && !descriptor_rejected && !context_fault;
    assign recovery_required=engine_fault || context_fault;
    assign stage_done_valid=!stage_flush && (descriptor_rejected || (active && engine_done));
    assign stage_done_status=descriptor_rejected ? BAD_DESCRIPTOR : (exact_terminal ? engine_status : BAD_CONTEXT);
    assign stage_output_bytes=active && exact_terminal ? engine_bytes : 0;
    assign engine_done_ready=active && (stage_done_ready || stage_flush);
    assign codec_release_ready=engine_idle && !waiting_clear && !codec_release_done_valid && !stage_flush;

    always_ff @(posedge clk) begin
        if(rst) begin
            active<=0;
            held<=0;
            descriptor_rejected<=0;
            context_fault<=0;
            next_lease<=1;
            waiting_clear<=0;
            codec_release_done_valid<=0;
        end else begin
            if(accepts) begin
                if(valid_descriptor) begin
                    active<=1;
                    active_lease<=next_lease;
                    active_slot<=stage_output_offset>=24'hf40000;
                    active_offset<=stage_output_offset;
                    next_lease<=&next_lease ? 32'd1 : next_lease+1'b1;
                end else descriptor_rejected<=1;
            end
            if(descriptor_rejected && (stage_done_ready || stage_flush)) descriptor_rejected<=0;
            if(engine_done && engine_done_ready) begin
                active<=0;
                if(!exact_terminal) context_fault<=1;
                if(exact_terminal && engine_status==0 && engine_bytes!=0) held<=1;
            end
            if(stage_flush && (held || output_leases!=0)) context_fault<=1;
            if(codec_release_done_valid && codec_release_done_ready) codec_release_done_valid<=0;
            if(release_fire) begin
                if(exact_release) waiting_clear<=1;
                else begin
                    codec_release_done_valid<=1;
                    codec_release_done_ok<=0;
                    context_fault<=1;
                end
            end
            if(waiting_clear) begin
                waiting_clear<=0;
                codec_release_done_valid<=1;
                codec_release_done_ok<=!output_leases[active_slot];
                if(output_leases[active_slot]) context_fault<=1;
                else held<=0;
            end
        end
    end

    assign memory_request.ar.len=0;
    assign memory_request.ar.size=5;
    assign memory_request.ar.burst=1;
    assign {memory_request.ar.lock,memory_request.ar.qos,memory_request.ar.prot,memory_request.ar.user_bits}='0;
    assign memory_request.aw.len=0;
    assign memory_request.aw.size=5;
    assign memory_request.aw.burst=1;
    assign {memory_request.aw.lock,memory_request.aw.qos,memory_request.aw.prot,memory_request.aw.user_bits}='0;
    assign memory_request.wlast=1;

    prores_av1_output_stage codec (
        .clk,.memory_clk,.rst,.memory_ready,.quiesce,.allow_overlap(1'b0),.quiesced(),.memory_idle(engine_idle),
        .recovery_required(engine_fault),.cmd_valid(engine_command),.cmd_ready(engine_ready),
        .cmd_bytes(stage_input_bytes),.cmd_output_offset(stage_output_offset),
        .cmd_slot(stage_output_offset>=24'hf40000),.cmd_lease(next_lease),
        .preload_valid(engine_command),.preload_ready(),.preload_bytes(stage_input_bytes),.preload_lease(next_lease),
        .cancel_valid(stage_flush && active),.cancel_slot(active_slot),.cancel_lease(active_lease),
        .release_valid(release_fire && exact_release),.release_slot(active_slot),.release_lease(active_lease),
        .output_leases,.hd_leases(),.decode_started(),.decode_slot(),.scale_started(),.scale_slot(),.read_started(),.read_slot(),
        .done_valid(engine_done),.done_ready(engine_done_ready),.done_status(engine_status),.done_bytes(engine_bytes),
        .done_output_offset(engine_offset),.done_slot(engine_slot),.done_lease(engine_lease),
        .arvalid(memory_request.ar.valid),.araddr(memory_request.ar.addr),.arid(memory_request.ar.id),
        .arready(memory_response.arready),.rready(memory_request.rready),.rvalid(memory_response.rvalid),
        .rid(memory_response.rid),.rlast(memory_response.rlast),.rresp(memory_response.rresp),.rdata(memory_response.rdata),
        .awvalid(memory_request.aw.valid),.awaddr(memory_request.aw.addr),.awid(memory_request.aw.id),
        .awready(memory_response.awready),.wvalid(memory_request.wvalid),.wdata(memory_request.wdata),
        .wstrb(memory_request.wstrb),.wready(memory_response.wready),.bready(memory_request.bready),
        .bvalid(memory_response.bvalid),.bid(memory_response.bid),.bresp(memory_response.bresp));
endmodule
