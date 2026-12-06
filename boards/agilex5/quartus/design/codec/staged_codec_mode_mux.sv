// Route one locked descriptor in the codec domain. Motion/reference state
// stays inside the selected backend until its own draining terminal.
module staged_codec_mode_mux (
    input logic clk, rst, flush,
    input logic command_valid, is_prores,
    output logic command_ready,
    input logic hevc_granted, prores_granted,
    output logic hevc_command_valid, prores_command_valid,
    input logic hevc_command_ready, prores_command_ready,
    input logic hevc_done_valid, prores_done_valid,
    output logic hevc_done_ready, prores_done_ready,
    input logic [7:0] hevc_status, prores_status,
    input logic [16:0] hevc_bytes, prores_bytes,
    input logic hevc_idle, prores_idle,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] done_bytes,
    output logic prefer_prores, stage_idle, allow_hevc_pio
);
    logic active, routed_prores;
    wire seeking=!rst && !flush && !active && command_valid;
    wire selected_done=routed_prores ? prores_done_valid : hevc_done_valid;
    wire selected_idle=routed_prores ? prores_idle : hevc_idle;
    assign prefer_prores=!rst && (active ? routed_prores : seeking && is_prores);
    assign hevc_command_valid=seeking && !is_prores && hevc_granted;
    assign prores_command_valid=seeking && is_prores && prores_granted;
    assign command_ready=!rst && !flush && !active &&
                         (is_prores ? prores_granted && prores_command_ready : hevc_granted && hevc_command_ready);
    assign stage_idle=!rst && !active && hevc_idle && prores_idle;
    assign allow_hevc_pio=hevc_granted && !active && !command_valid && !flush;
    assign done_valid=!rst && !flush && active && selected_done;
    assign done_status=routed_prores ? prores_status : hevc_status;
    assign done_bytes=routed_prores ? prores_bytes : hevc_bytes;
    assign hevc_done_ready=active && !routed_prores && (done_ready || flush);
    assign prores_done_ready=active && routed_prores && (done_ready || flush);

    always_ff @(posedge clk) begin
        if(rst) active<=0;
        else if(command_valid && command_ready) begin
            active<=1;
            routed_prores<=is_prores;
        end else if(active && ((selected_done && (done_ready || flush)) || (flush && selected_idle))) begin
            active<=0;
        end
    end
endmodule
