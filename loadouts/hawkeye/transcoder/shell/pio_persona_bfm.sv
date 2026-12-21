// Synthetic command endpoint for the BAR and DDR transport regression.
module pio_persona_bfm #(
    parameter logic [63:0] BASE = 0
) (
    input logic clk,
    input logic reset,
    input logic quiesce,
    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid,
    output logic command_ready,
    input logic force_keyframe,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input logic release_valid,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic quiesced
);
    typedef enum logic [1:0] {IDLE, REPORT, HOLD} state_t;
    state_t state;
    assign command_ready = !reset && !quiesce && state == IDLE;
    assign quiesced = state == IDLE;
    assign result_valid = !reset && state == REPORT;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            result <= '0;
        end else begin
            case (state)
                IDLE: if (command_valid && command_ready) begin
                    if (command.input_address != BASE || command.output_address != BASE + 64'h00b4_0000)
                        $fatal(1, "host presented the wrong codec aperture");
                    result.tag <= command.tag;
                    result.output_length <= 13;
                    result.status <= 0;
                    result.keyframe <= force_keyframe;
                    state <= REPORT;
                end
                REPORT: state <= HOLD;
                HOLD: if (release_valid && release_tag == result.tag) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
