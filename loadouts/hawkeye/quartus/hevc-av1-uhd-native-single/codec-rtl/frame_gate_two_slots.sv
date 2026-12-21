// Per-stream admission for a two-slot persona. Sequence bit zero selects the
// input/output slot, as in prores_two_slot_lane. Completion stays in admission
// order. A published slot remains owned until the host releases its exact tag.
module frame_gate_two_slots #(
    parameter bit SINGLE_SLOT = 1'b0,
    parameter logic [63:0] INPUT_BASE = 64'h0000_0000,
    parameter logic [63:0] OUTPUT_BASE = 64'h00b4_0000,
    parameter logic [63:0] SLOT_STRIDE = 64'h0040_0000,
    parameter logic [63:0] INPUT_BYTES = 64'h003f_ff80,
    parameter logic [63:0] OUTPUT_BYTES = 64'h0001_0000
) (
    input logic clk, reset_n,
    input logic admission_open,
    input logic [31:0] persona_epoch,
    input logic persona_random_access_required,
    output logic random_access_completed,

    input logic stream_reset_valid,
    output logic stream_reset_ready, stream_reset_done,
    output logic [31:0] stream_epoch,
    input logic stream_backend_idle,
    output logic stream_idle,
    output logic [1:0] slot_free,

    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid,
    output logic command_ready,
    output hawkeye_frame_pkg::frame_command_t persona_command,
    output logic persona_command_valid,
    input logic persona_command_ready,
    output logic force_keyframe,

    input hawkeye_frame_pkg::persona_result_t persona_result,
    input logic persona_result_valid,
    input hawkeye_frame_pkg::frame_tag_t fence_tag,
    input logic fence_valid,

    output hawkeye_frame_pkg::frame_completion_t completion,
    output logic completion_valid,
    input logic completion_ready,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    input logic host_release_valid,
    output hawkeye_frame_pkg::frame_tag_t persona_release_tag,
    output logic persona_release_valid
);
    import hawkeye_frame_pkg::*;

    typedef enum logic [2:0] {FREE, QUEUED, ACTIVE, FINISHED, LEASED} state_t;
    state_t states [2];
    frame_command_t commands [2];
    frame_completion_t completions [2];
    logic [1:0] pending, keys, key_done, lease_release;
    logic oldest, issue_slot, command_slot, require_keyframe;
    logic reset_pending, stream_needs_access, sequence_known, persona_qualified;
    logic [31:0] last_persona_epoch, last_sequence, qualified_persona_epoch;
    logic [7:0] command_error;
    logic [64:0] input_address, output_address, input_extent, output_extent;
    logic accepted, completed, issued;

    assign slot_free = {!SINGLE_SLOT && states[1] == FREE, states[0] == FREE};
    assign stream_idle = slot_free[0] && (SINGLE_SLOT || slot_free[1]);
    assign stream_reset_ready = reset_n && !reset_pending;
    assign require_keyframe = stream_needs_access || (persona_random_access_required &&
                              !(persona_qualified && qualified_persona_epoch == persona_epoch));
    assign command_slot = !SINGLE_SLOT && command.tag.sequence_id[0];
    assign input_address = {1'b0, INPUT_BASE} + (command_slot ? {1'b0, SLOT_STRIDE} : 65'd0);
    assign output_address = {1'b0, OUTPUT_BASE} + (command_slot ? {1'b0, SLOT_STRIDE} : 65'd0);
    assign input_extent = {1'b0, command.input_address} + {33'b0, command.input_length};
    assign output_extent = {1'b0, command.output_address} + {33'b0, command.output_capacity};
    assign command_ready = reset_n && admission_open && !reset_pending && !stream_reset_valid &&
                           slot_free[command_slot] && !(|keys);
    assign accepted = command_valid && command_ready;

    assign issue_slot = states[oldest] == QUEUED ? oldest : !oldest;
    assign persona_command = commands[issue_slot];
    assign persona_command_valid = states[issue_slot] == QUEUED;
    assign force_keyframe = persona_command_valid && keys[issue_slot];
    assign issued = persona_command_valid && persona_command_ready;
    assign completion = completions[oldest];
    assign completion_valid = states[oldest] == FINISHED;
    assign completed = completion_valid && completion_ready;
    assign persona_release_tag = host_release_tag;
    assign persona_release_valid = |lease_release;

    always_comb begin
        command_error = FRAME_OK;
        if (command.tag.persona_epoch != persona_epoch || command.tag.stream_epoch != stream_epoch ||
            (sequence_known && last_persona_epoch == persona_epoch && command.tag.sequence_id <= last_sequence))
            command_error = STALE_COMMAND;
        else if ((!command.eos && command.input_length == 0) || command.output_capacity == 0 ||
                 (command.input_length != 0 && ({1'b0, command.input_address} != input_address || input_extent[64] ||
                                                64'(command.input_length) > INPUT_BYTES)) ||
                 {1'b0, command.output_address} != output_address || output_extent[64] ||
                 64'(command.output_capacity) > OUTPUT_BYTES)
            command_error = BAD_BUFFER;
        else if (require_keyframe && command.input_length != 0 && !command.random_access)
            command_error = NEED_RANDOM_ACCESS;
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            oldest <= 0;
            reset_pending <= 0;
            stream_reset_done <= 0;
            stream_needs_access <= 1;
            stream_epoch <= 0;
            sequence_known <= 0;
            last_persona_epoch <= 0;
            last_sequence <= 0;
            persona_qualified <= 0;
            qualified_persona_epoch <= 0;
            random_access_completed <= 0;
        end else begin
            stream_reset_done <= 0;
            random_access_completed <= |key_done;
            if (|key_done) begin
                stream_needs_access <= 0;
                persona_qualified <= 1;
                qualified_persona_epoch <= persona_epoch;
            end
            if (stream_reset_valid && stream_reset_ready) reset_pending <= 1;
            if (reset_pending && stream_idle && stream_backend_idle) begin
                stream_epoch <= stream_epoch + 32'd1;
                stream_needs_access <= 1;
                sequence_known <= 0;
                reset_pending <= 0;
                stream_reset_done <= 1;
            end
            if (completed && pending[!oldest]) oldest <= !oldest;
            if (accepted && (!(|pending) || (completed && !pending[!oldest]))) oldest <= command_slot;
            if (accepted && command_error != STALE_COMMAND) begin
                sequence_known <= 1;
                last_persona_epoch <= persona_epoch;
                last_sequence <= command.tag.sequence_id;
            end
        end
    end

    for (genvar slot = 0; slot < 2; slot++) begin : frames
        frame_command_t saved;
        frame_completion_t terminal;
        logic accepted_here, issued_here, completed_here, active_here;
        logic owns_lease, fence_seen, result_seen, need_keyframe;
        logic matching_result, matching_fence, invalid_result, good_result, finished_here;

        assign commands[slot] = saved;
        assign completions[slot] = terminal;
        assign pending[slot] = states[slot] != FREE && states[slot] != LEASED;
        assign keys[slot] = need_keyframe && (states[slot] == QUEUED || states[slot] == ACTIVE);
        assign accepted_here = accepted && command_slot == 1'(slot);
        assign issued_here = issued && issue_slot == 1'(slot);
        assign completed_here = completed && oldest == 1'(slot);
        assign active_here = issued_here || states[slot] == ACTIVE;
        assign matching_result = active_here && persona_result_valid && persona_result.tag == saved.tag && !result_seen;
        assign matching_fence = active_here && fence_valid && fence_tag == saved.tag;
        assign invalid_result = persona_result.output_length > saved.output_capacity ||
                                (persona_result.status == FRAME_OK &&
                                 ((need_keyframe && !persona_result.keyframe) || (!saved.eos && persona_result.output_length == 0)));
        assign good_result = !invalid_result && persona_result.status == FRAME_OK;
        assign finished_here = active_here && (fence_seen || matching_fence) && (result_seen || matching_result);
        assign key_done[slot] = finished_here && need_keyframe &&
                                (matching_result ? good_result : terminal.status == FRAME_OK);
        assign lease_release[slot] = (states[slot] == LEASED || (completed_here && owns_lease)) &&
                                     host_release_valid && host_release_tag == saved.tag;

        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) begin
                states[slot] <= FREE;
                saved <= '0;
                terminal <= '0;
                need_keyframe <= 0;
                owns_lease <= 0;
                fence_seen <= 0;
                result_seen <= 0;
            end else if (accepted_here) begin
                saved <= command;
                terminal <= {command.tag, command.output_buffer, 32'd0, command.pts, command.dts, command_error, 1'b0};
                need_keyframe <= require_keyframe && command.input_length != 0;
                owns_lease <= 0;
                fence_seen <= 0;
                result_seen <= 0;
                states[slot] <= command_error == FRAME_OK ? QUEUED : FINISHED;
            end else begin
                if (issued_here) states[slot] <= ACTIVE;
                if (matching_fence) fence_seen <= 1;
                if (matching_result) begin
                    result_seen <= 1;
                    owns_lease <= persona_result.status == FRAME_OK &&
                                  (!saved.eos || persona_result.output_length != 0);
                    terminal.status <= invalid_result ? BAD_RESULT : persona_result.status;
                    if (good_result) begin
                        terminal.output_length <= persona_result.output_length;
                        terminal.keyframe <= persona_result.keyframe;
                    end
                end
                if (finished_here) states[slot] <= FINISHED;
                if (completed_here) states[slot] <= owns_lease ? LEASED : FREE;
                if (lease_release[slot]) states[slot] <= FREE;
            end
        end
    end
endmodule
