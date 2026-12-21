module hawkeye_static_control #(
    parameter logic [255:0] BASE_ID = '0,
    parameter logic [31:0] INTERFACE_VERSION = 32'd1,
    parameter logic [31:0] BOOT_PERSONA_ID = 32'd1,
    parameter logic [63:0] STREAM_STRIDE = 64'h4000_0000,
    parameter logic [63:0] INPUT_BYTES = 64'h0080_0000,
    parameter logic [63:0] OUTPUT_OFFSET = 64'h00b4_0000,
    parameter logic [63:0] OUTPUT_BYTES = 64'h000c_0000,
    parameter int PR_WATCHDOG_CYCLES = 100000000
) (
    input logic clk,
    input logic reset_n,

    input logic swap_valid,
    output logic swap_ready,
    input logic [255:0] swap_base_id,
    input logic [31:0] swap_interface_version,
    input logic [31:0] swap_persona_id,
    input logic swap_image_verified,
    output logic [31:0] generation,
    output logic [31:0] running_persona_id,
    output logic [3:0] control_state,
    output logic [2:0] control_status,

    input logic [1:0] stream_reset_valid,
    output logic [1:0] stream_reset_ready,
    output logic [1:0] stream_reset_done,
    output logic [1:0][31:0] stream_epoch,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0] command,
    input logic [1:0] command_valid,
    output logic [1:0] command_ready,
    output logic [1:0][$bits(hawkeye_frame_pkg::frame_completion_t)-1:0] completion,
    output logic [1:0] completion_valid,
    input logic [1:0] completion_ready,

    output logic isolated,
    output logic persona_reset,
    output logic persona_quiesce,
    input logic [1:0] persona_idle,
    output logic [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0] persona_command,
    output logic [1:0] persona_command_valid,
    input logic [1:0] persona_command_ready,
    output logic [1:0] force_keyframe,
    input logic [1:0][$bits(hawkeye_frame_pkg::persona_result_t)-1:0] persona_result,
    input logic [1:0] persona_result_valid,
    input logic identity_valid,
    input logic [31:0] identity_persona_id,
    input logic [1:0] output_release_valid,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] output_release_tag,
    output logic [1:0] persona_release_valid,
    output logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] persona_release_tag,

    input logic memory_idle,
    input logic dma_idle,
    input logic fences_idle,
    input logic [1:0] fence_valid,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] fence_tag,

    output logic image_start_valid,
    input logic image_start_ready,
    output logic [31:0] image_persona_id,
    input logic image_idle,
    output logic image_abort,
    input logic image_error,
    input logic image_word_valid,
    output logic image_word_ready,
    input logic [31:0] image_word_data,
    input logic image_word_last,

    output logic pr_nreset,
    output logic [3:0] pr_address,
    output logic pr_read,
    output logic pr_write,
    output logic [31:0] pr_writedata,
    input logic [31:0] pr_readdata,
    input logic pr_waitrequest,
    output logic [2:0] last_pr_status,
    output logic [2:0] failure_reason
);
    logic admission_open;
    logic [1:0] gate_idle, random_access_completed, random_access_required;
    logic load_valid, load_ready, load_result_valid, load_result_ready, load_succeeded;
    logic [31:0] load_persona_id;
    logic [1:0] gated_command_valid;

    persona_switch #(.BASE_ID(BASE_ID), .INTERFACE_VERSION(INTERFACE_VERSION),
                     .BOOT_PERSONA_ID(BOOT_PERSONA_ID)) control (
        .clk, .reset_n, .swap_valid, .swap_ready, .swap_base_id, .swap_interface_version,
        .swap_persona_id, .swap_image_verified, .stream_idle(gate_idle & persona_idle),
        .memory_idle, .dma_idle, .fences_idle,
        .admission_open, .random_access_completed, .random_access_required, .isolated, .persona_reset,
        .load_valid, .load_ready, .load_persona_id, .load_result_valid, .load_result_ready,
        .load_succeeded, .identity_valid, .identity_persona_id,
        .completion_generation(generation), .completion_generation_current(),
        .generation, .running_persona_id, .control_state, .control_status
    );

    assign persona_quiesce = !admission_open && (&gate_idle);
    assign persona_command_valid = gated_command_valid & {2{!isolated}};
    for (genvar stream = 0; stream < 2; stream++) begin : streams
        localparam logic [63:0] BASE = stream * STREAM_STRIDE;
        hawkeye_frame_pkg::frame_tag_t release_tag;
        assign release_tag = output_release_tag[stream];
        assign persona_release_tag[stream] = release_tag;
        assign persona_release_valid[stream] = output_release_valid[stream] && !isolated &&
                                                release_tag.persona_epoch == generation &&
                                                release_tag.stream_epoch == stream_epoch[stream];
        frame_gate #(.INPUT_BASE(BASE), .INPUT_END(BASE + INPUT_BYTES),
                     .OUTPUT_BASE(BASE + OUTPUT_OFFSET), .OUTPUT_END(BASE + OUTPUT_OFFSET + OUTPUT_BYTES)) gate (
            .clk, .reset_n, .admission_open, .persona_epoch(generation),
            .persona_random_access_required(random_access_required[stream]),
            .random_access_completed(random_access_completed[stream]),
            .stream_reset_valid(stream_reset_valid[stream]), .stream_reset_ready(stream_reset_ready[stream]),
            .stream_reset_done(stream_reset_done[stream]), .stream_epoch(stream_epoch[stream]),
            .stream_backend_idle(persona_idle[stream]),
            .stream_idle(gate_idle[stream]), .command(command[stream]), .command_valid(command_valid[stream]),
            .command_ready(command_ready[stream]), .persona_command(persona_command[stream]),
            .persona_command_valid(gated_command_valid[stream]),
            .persona_command_ready(persona_command_ready[stream] && !isolated), .force_keyframe(force_keyframe[stream]),
            .persona_result(persona_result[stream]), .persona_result_valid(persona_result_valid[stream] && !isolated),
            .fence_valid(fence_valid[stream] && !isolated), .fence_tag(fence_tag[stream]),
            .completion(completion[stream]), .completion_valid(completion_valid[stream]),
            .completion_ready(completion_ready[stream])
        );
    end

    arria10_pr_loader #(.WATCHDOG_CYCLES(PR_WATCHDOG_CYCLES)) loader (
        .clk, .reset_n, .isolated, .load_valid, .load_ready, .load_persona_id,
        .load_result_valid, .load_result_ready, .load_succeeded, .image_start_valid, .image_start_ready,
        .image_persona_id, .image_idle, .image_abort, .image_error, .image_word_valid, .image_word_ready,
        .image_word_data, .image_word_last, .pr_nreset, .pr_address, .pr_read, .pr_write,
        .pr_writedata, .pr_readdata, .pr_waitrequest, .last_pr_status, .failure_reason
    );
endmodule
