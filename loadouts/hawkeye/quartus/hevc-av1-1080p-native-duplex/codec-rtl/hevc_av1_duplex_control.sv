module hevc_av1_duplex_control #(
    parameter logic [63:0] INPUT_ADDRESS = 0,
    parameter logic [63:0] OUTPUT_ADDRESS = 0,
    parameter logic [23:0] MIN_INPUT_BYTES = 1,
    parameter logic [23:0] MAX_INPUT_BYTES = 24'h800000
) (
    input  logic clk,
    input  logic reset,
    input  logic quiesce,
    output logic quiesced,

    input  hawkeye_frame_pkg::frame_command_t command,
    input  logic command_valid,
    output logic command_ready,
    input  logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input  logic release_valid,
    input  hawkeye_frame_pkg::frame_tag_t release_tag,

    output logic core_reset,
    input  logic core_quiesced,
    output logic core_valid,
    input  logic core_ready,
    output logic [31:0] core_lease,
    output logic [23:0] core_input_bytes,
    input  logic core_done,
    output logic core_done_ready,
    input  logic [7:0] core_status,
    input  logic [16:0] core_bytes,
    output logic core_release
);
    import hawkeye_frame_pkg::*;

    typedef enum logic [2:0] {IDLE, CLEAR, ISSUE, ENCODE, REPORT, HOLD_OUTPUT} state_t;
    state_t state;
    logic [1:0] phase;
    logic descriptor_valid;

    wire [63:0] slot_offset = command.tag.sequence_id[0] ? 64'h00400000 : 64'd0;
    assign descriptor_valid = command.input_address == INPUT_ADDRESS + slot_offset &&
                              command.output_address == OUTPUT_ADDRESS + slot_offset &&
                              command.input_length >= {8'd0, MIN_INPUT_BYTES} &&
                              command.input_length <= {8'd0, MAX_INPUT_BYTES} && command.output_capacity >= 32'd65536;
    assign command_ready = !quiesce && quiesced;
    assign quiesced = !reset && state == IDLE && core_quiesced;
    assign result_valid = !reset && state == REPORT;
    assign core_reset = reset || state == CLEAR;
    assign core_valid = state == ISSUE;
    assign core_done_ready = state == ENCODE;
    assign core_release = state == HOLD_OUTPUT && release_valid && release_tag == result.tag;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state <= IDLE;
            phase <= 0;
            core_lease <= 0;
            core_input_bytes <= 0;
            result <= '0;
        end else begin
            case (state)
                IDLE: if (command_valid && command_ready) begin
                    result.tag <= command.tag;
                    result.status <= FRAME_OK;
                    result.output_length <= 0;
                    result.keyframe <= 0;
                    if (command.eos && command.input_length == 0) begin
                        state <= REPORT;
                    end else if (!descriptor_valid) begin
                        result.status <= BAD_BUFFER;
                        state <= REPORT;
                    end else begin
                        core_input_bytes <= command.input_length[23:0];
                        if (core_lease == 32'hffff_ffff) begin
                            core_lease <= 1;
                            state <= CLEAR;
                        end else begin
                            core_lease <= core_lease + 1'b1;
                            state <= (force_keyframe && phase != 0) ? CLEAR : ISSUE;
                        end
                    end
                end
                CLEAR: begin
                    phase <= 0;
                    state <= ISSUE;
                end
                ISSUE: if (core_ready) state <= ENCODE;
                ENCODE: if (core_done) begin
                    if (core_status == 0) begin
                        result.output_length <= {15'd0, core_bytes};
                        result.keyframe <= phase == 0;
                        phase <= phase == 2 ? 0 : phase + 1'b1;
                    end else begin
                        result.status <= {2'b10, core_status[5:0]};
                    end
                    state <= REPORT;
                end
                REPORT: state <= result.output_length != 0 ? HOLD_OUTPUT : IDLE;
                HOLD_OUTPUT: if (core_release) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
