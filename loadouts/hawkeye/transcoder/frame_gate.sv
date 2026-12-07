module frame_gate #(
    parameter logic [63:0] INPUT_BASE   = 64'h0000_0000,
    parameter logic [63:0] INPUT_END    = 64'h0080_0000,
    parameter logic [63:0] OUTPUT_BASE = 64'h0080_0000,
    parameter logic [63:0] OUTPUT_END  = 64'h00c0_0000
) (
    input  logic clk,
    input  logic reset_n,
    input  logic admission_open,
    input  logic [31:0] persona_epoch,
    input  logic persona_random_access_required,
    output logic random_access_completed,

    input  logic stream_reset_valid,
    output logic stream_reset_ready,
    output logic stream_reset_done,
    output logic [31:0] stream_epoch,
    output logic stream_idle,
    input  logic stream_backend_idle,

    input  hawkeye_frame_pkg::frame_command_t command,
    input  logic command_valid,
    output logic command_ready,

    output hawkeye_frame_pkg::frame_command_t persona_command,
    output logic persona_command_valid,
    input  logic persona_command_ready,
    output logic force_keyframe,

    input  hawkeye_frame_pkg::persona_result_t persona_result,
    input  logic persona_result_valid,
    input  logic fence_valid,
    input  hawkeye_frame_pkg::frame_tag_t fence_tag,

    output hawkeye_frame_pkg::frame_completion_t completion,
    output logic completion_valid,
    input  logic completion_ready
);
    import hawkeye_frame_pkg::*;

    typedef enum logic [2:0] {IDLE, ISSUE, ACTIVE, RETIRE, COMPLETE} state_t;
    state_t state;
    logic reset_pending;
    logic stream_random_access_required;
    logic require_keyframe;
    logic fence_seen;
    logic matching_fence;
    logic [7:0] command_error;
    logic invalid_result;
    logic sequence_known;
    logic [31:0] last_persona_epoch;
    logic [31:0] last_sequence;

    function automatic logic contains_range(
        input logic [63:0] address,
        input logic [31:0] length,
        input logic [63:0] base_address,
        input logic [63:0] end_address
    );
        logic [64:0] extent;
        extent = {1'b0, address} + {33'b0, length};
        return address >= base_address && address < end_address && extent <= {1'b0, end_address};
    endfunction

    assign stream_idle = state == IDLE;
    assign stream_reset_ready = !reset_pending;
    assign command_ready = stream_idle && admission_open && !reset_pending && !stream_reset_valid;
    assign persona_command_valid = state == ISSUE;
    assign completion_valid = state == COMPLETE;
    assign require_keyframe = persona_random_access_required || stream_random_access_required;
    assign matching_fence = fence_valid && fence_tag == persona_command.tag;
    assign invalid_result = persona_result.output_length > persona_command.output_capacity ||
                            (persona_result.status == FRAME_OK &&
                             ((force_keyframe && !persona_result.keyframe) ||
                              (!persona_command.eos && persona_result.output_length == 0)));

    always_comb begin
        command_error = FRAME_OK;
        if (command.tag.persona_epoch != persona_epoch || command.tag.stream_epoch != stream_epoch ||
            (sequence_known && last_persona_epoch == persona_epoch && command.tag.sequence_id <= last_sequence))
            command_error = STALE_COMMAND;
        else if ((!command.eos && command.input_length == 0) || command.output_capacity == 0 ||
                 (command.input_length != 0 && !contains_range(command.input_address, command.input_length,
                                                              INPUT_BASE, INPUT_END)) ||
                 !contains_range(command.output_address, command.output_capacity, OUTPUT_BASE, OUTPUT_END))
            command_error = BAD_BUFFER;
        else if (require_keyframe && command.input_length != 0 && !command.random_access)
            command_error = NEED_RANDOM_ACCESS;
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            state <= IDLE;
            reset_pending <= 0;
            stream_epoch <= 0;
            stream_reset_done <= 0;
            stream_random_access_required <= 1;
            random_access_completed <= 0;
            force_keyframe <= 0;
            persona_command <= '0;
            completion <= '0;
            fence_seen <= 0;
            sequence_known <= 0;
            last_persona_epoch <= 0;
            last_sequence <= 0;
        end else begin
            stream_reset_done <= 0;
            random_access_completed <= 0;
            if (stream_reset_valid && stream_reset_ready)
                reset_pending <= 1;

            case (state)
                IDLE: begin
                    if (reset_pending && stream_backend_idle) begin
                        stream_epoch <= stream_epoch + 32'd1;
                        stream_random_access_required <= 1;
                        sequence_known <= 0;
                        reset_pending <= 0;
                        stream_reset_done <= 1;
                    end else if (command_valid && command_ready) begin
                        completion.tag <= command.tag;
                        completion.pts <= command.pts;
                        completion.dts <= command.dts;
                        completion.output_buffer <= command.output_buffer;
                        completion.output_length <= 0;
                        completion.keyframe <= 0;
                        completion.status <= command_error;
                        if (command_error != STALE_COMMAND) begin
                            sequence_known <= 1;
                            last_persona_epoch <= persona_epoch;
                            last_sequence <= command.tag.sequence_id;
                        end
                        if (command_error == FRAME_OK) begin
                            persona_command <= command;
                            force_keyframe <= require_keyframe && command.input_length != 0;
                            fence_seen <= 0;
                            state <= ISSUE;
                        end else begin
                            state <= COMPLETE;
                        end
                    end
                end
                ISSUE: if (persona_command_ready) state <= ACTIVE;
                ACTIVE: begin
                    if (matching_fence) fence_seen <= 1;
                    if (persona_result_valid && persona_result.tag == persona_command.tag) begin
                        completion.status <= invalid_result ? BAD_RESULT : persona_result.status;
                        if (!invalid_result && persona_result.status == FRAME_OK) begin
                            completion.output_length <= persona_result.output_length;
                            completion.keyframe <= persona_result.keyframe;
                        end
                        state <= RETIRE;
                    end
                end
                RETIRE: if (fence_seen || matching_fence) begin
                    if (force_keyframe && completion.status == FRAME_OK) begin
                        stream_random_access_required <= 0;
                        random_access_completed <= 1;
                    end
                    state <= COMPLETE;
                end
                COMPLETE: if (completion_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
