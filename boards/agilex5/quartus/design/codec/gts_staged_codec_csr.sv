// Optional BAR words 22–31 in the DMA extension. A trusted host fills the
// fixed scratch ranges through DMA and releases DMA ownership before launch.
// The bound session keeps sequence and PTS available until explicit pop.
module gts_staged_codec_csr #(
    parameter bit ENABLE_PRORES=0,
    localparam int COUNT_BITS=ENABLE_PRORES ? 24 : 17,
    localparam int COMMAND_BITS=2*24+COUNT_BITS+int'(ENABLE_PRORES)
) (
    input  logic host_clk, codec_clk, flush_async,
    input  logic registered_session, pio_quiet, dma_quiet,
    input  logic [31:0] session_id,
    output logic stage_locked,
    input  logic csr_write,
    input  logic [4:0] csr_index,
    input  logic [31:0] csr_wdata,
    output logic [31:0] csr_rdata,
    input  logic prores_seal_valid,
    input  logic [23:0] prores_seal_bytes,
    input  logic [31:0] prores_seal_session,
    output logic prores_seal_consume,
    output logic prores_output_publish,
    output logic [23:0] prores_output_offset,
    output logic [16:0] prores_output_bytes,
    output logic [31:0] prores_output_session,

    output logic stage_command_valid,
    input  logic stage_command_ready,
    output logic [23:0] stage_input_offset, stage_output_offset,
    output logic [COUNT_BITS-1:0] stage_input_bytes,
    output logic stage_input_is_prores,
    input  logic stage_done_valid,
    output logic stage_done_ready, stage_flush,
    input  logic [7:0] stage_done_status,
    input  logic [16:0] stage_output_bytes
);
    localparam logic [31:0] LAUNCH=32'h43535431, POP=32'h504f5031;
    localparam logic [7:0] LOST_PERMIT=8'hc4;
    localparam logic [7:0] NO_PRORES_UPLOAD=8'hc5;
    logic host_active, codec_active, submit_ready, result_waiting, result_waiting_cdc, result_ready;
    logic pending, delivered, access_error;
    logic [31:0] input_offset, output_offset, input_bytes, command_sequence;
    logic [63:0] command_pts;
    logic [31:0] command_session;
    logic [7:0] result_status;
    logic [16:0] result_bytes;
    logic [24:0] result_data;
    logic [COMMAND_BITS-1:0] submit_data, received_data;

    wire permitted=registered_session && session_id!=0 && pio_quiet && dma_quiet;
    wire current_permit=permitted && session_id==command_session;
    wire count_format_ok=input_bytes[31] ? ENABLE_PRORES && input_bytes[30:24]==0 : input_bytes[30:17]==0;
    wire metadata_ok=input_offset[31:24]==0 && output_offset[31:24]==0 && count_format_ok;
    wire prores_selected=ENABLE_PRORES && input_bytes[31];
    wire seal_matches=prores_seal_valid && prores_seal_bytes==input_bytes[23:0] &&
                      prores_seal_session==session_id && input_offset==0;
    wire request_accepted=csr_write && csr_index==28 && !stage_locked && permitted && metadata_ok && csr_wdata==LAUNCH;
    assign prores_seal_consume=host_active && request_accepted && prores_selected && seal_matches;
    assign prores_output_publish=prores_selected && result_waiting_cdc && result_ready &&
                                  result_data[24:17]==0 && result_data[16:0]!=0;
    assign prores_output_offset=output_offset[23:0];
    assign prores_output_bytes=result_data[16:0];
    assign prores_output_session=command_session;
    wire submit_valid=host_active && pending && current_permit;
    assign result_ready=host_active && stage_locked && delivered && !result_waiting;
    assign stage_flush=!codec_active;
    if(ENABLE_PRORES) begin : negotiate_prores
        assign submit_data={input_offset[23:0],output_offset[23:0],input_bytes[31],input_bytes[23:0]};
        assign {stage_input_offset,stage_output_offset,stage_input_is_prores,stage_input_bytes}=received_data;
    end else begin : hevc_only
        assign submit_data={input_offset[23:0],output_offset[23:0],input_bytes[16:0]};
        assign {stage_input_offset,stage_output_offset,stage_input_bytes}=received_data;
        assign stage_input_is_prores=0;
    end

    packet_cdc #(.CMD_BITS(COMMAND_BITS),.COMPLETION_BITS(25)) codec_stage (
        .host_clk,.codec_clk,.flush_async,.host_active,.codec_active,
        .host_submit_valid(submit_valid),.host_submit_ready(submit_ready),
        .host_submit_data(submit_data),
        .codec_submit_valid(stage_command_valid),.codec_submit_ready(stage_command_ready),
        .codec_submit_data(received_data),
        .codec_done_valid(stage_done_valid),.codec_done_ready(stage_done_ready),
        .codec_done_data({stage_done_status,stage_output_bytes}),
        .host_done_valid(result_waiting_cdc),.host_done_ready(result_ready),.host_done_data(result_data)
    );

    always_comb begin
        case (csr_index)
            22: csr_rdata=input_offset;
            23: csr_rdata=output_offset;
            24: csr_rdata=input_bytes;
            25: csr_rdata=command_sequence;
            26: csr_rdata=command_pts[31:0];
            27: csr_rdata=command_pts[63:32];
            28: csr_rdata={27'b0,ENABLE_PRORES,permitted,access_error,result_waiting,stage_locked};
            29: csr_rdata=result_waiting ? {result_status,7'b0,result_bytes} : 0;
            30: csr_rdata=stage_locked ? command_session : 0;
            31: csr_rdata=32'h53544731;
            default: csr_rdata=0;
        endcase
    end

    always_ff @(posedge host_clk) begin
        if (!host_active) begin
            stage_locked<=0;
            result_waiting<=0;
            pending<=0;
            delivered<=0;
            access_error<=0;
            input_offset<=0;
            output_offset<=0;
            input_bytes<=0;
            command_sequence<=0;
            command_pts<=0;
        end else begin
            if (pending && !current_permit) begin
                pending<=0;
                result_waiting<=1;
                result_status<=LOST_PERMIT;
                result_bytes<=0;
            end else if (submit_valid && submit_ready) begin
                pending<=0;
                delivered<=1;
            end
            if (result_waiting_cdc && result_ready) begin
                delivered<=0;
                result_waiting<=1;
                {result_status,result_bytes}<=result_data;
            end
            if (csr_write) begin
                case (csr_index)
                    22: if (!stage_locked) input_offset<=csr_wdata;
                    23: if (!stage_locked) output_offset<=csr_wdata;
                    24: if (!stage_locked) input_bytes<=csr_wdata;
                    25: if (!stage_locked) command_sequence<=csr_wdata;
                    26: if (!stage_locked) command_pts[31:0]<=csr_wdata;
                    27: if (!stage_locked) command_pts[63:32]<=csr_wdata;
                    28: if (request_accepted) begin
                            stage_locked<=1;
                            access_error<=0;
                            command_session<=session_id;
                            if(prores_selected && !seal_matches) begin
                                result_waiting<=1;
                                result_status<=NO_PRORES_UPLOAD;
                                result_bytes<=0;
                            end else pending<=1;
                        end else access_error<=1;
                    31: if (result_waiting && csr_wdata==POP) begin
                            result_waiting<=0;
                            stage_locked<=0;
                        end else access_error<=1;
                    default: ;
                endcase
            end
        end
    end
endmodule
