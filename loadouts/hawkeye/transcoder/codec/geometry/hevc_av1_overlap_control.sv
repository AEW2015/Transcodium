// One ordered HEVC stream and one AV1 encoder with two independent jobs.
// Sequence parity selects the descriptor slot. The stream begins at parity
// zero, and each accepted command advances to the opposite parity.
module hevc_av1_overlap_control #(
    parameter logic [63:0] DDR_BASE = 0
) (
    input logic clk, reset, clk_reset, memory_ready, quiesce,
    output logic quiesced, recovery_required, core_reset,
    input hawkeye_frame_pkg::frame_command_t command,
    input logic command_valid, force_keyframe,
    output logic command_ready,
    output hawkeye_frame_pkg::persona_result_t result,
    output logic result_valid,
    input logic release_valid,
    input hawkeye_frame_pkg::frame_tag_t release_tag,
    output logic decoder_start, decoder_slot,
    output logic [16:0] compressed_bytes,
    input logic decoder_ready, decoder_idle, decoder_done,
    input logic decoder_recovery, committed_bank, reference_valid,
    input logic [7:0] decoder_status,
    output logic encoder_start, encoder_slot, encoder_bank,
    input logic encoder_ready, encoder_done, encoder_recovery,
    input logic [7:0] encoder_status,
    input logic [16:0] encoded_bytes
);
    import hawkeye_frame_pkg::*;
    typedef enum logic [2:0] {FREE, QUEUED, DECODING, RAW, ENCODING, FINISHED, LEASED} state_t;
    state_t states [2];
    frame_tag_t tags [2];
    logic [16:0] sizes [2], lengths [2];
    logic [7:0] statuses [2];
    logic [1:0] raw_banks, keyframes;
    logic admit_slot, report_slot, clear_context;
    logic [1:0] phase;

    wire release_slot = release_tag.sequence_id[0];
    wire descriptor_valid = command.input_address == DDR_BASE + (admit_slot ? 64'h10000 : 64'd0) &&
                            command.output_address == DDR_BASE + (admit_slot ? 64'hb50000 : 64'hb40000) &&
                            command.input_length != 0 && command.input_length <= 32'd65536 &&
                            command.output_capacity >= 32'd65536;
    wire take_command = command_valid && command_ready;
    wire raw0_busy = states[0] == RAW && statuses[0] == FRAME_OK || states[0] == ENCODING;
    wire raw1_busy = states[1] == RAW && statuses[1] == FRAME_OK || states[1] == ENCODING;
    wire candidate_busy = (raw0_busy && raw_banks[0] != committed_bank) ||
                          (raw1_busy && raw_banks[1] != committed_bank);
    localparam logic [7:0] DEPENDENCY_FAILED = 8'ha3;

    assign core_reset = reset || clear_context;
    assign recovery_required = !reset && (decoder_recovery || encoder_recovery);
    assign quiesced = !clk_reset && states[0] == FREE && states[1] == FREE && decoder_idle && encoder_ready;
    assign command_ready = !clk_reset && memory_ready && !quiesce && !recovery_required &&
                           command.tag.sequence_id[0] == admit_slot && states[admit_slot] == FREE &&
                           (!force_keyframe || quiesced);
    assign result_valid = !clk_reset && states[report_slot] == FINISHED;
    assign result = {tags[report_slot], {15'd0, lengths[report_slot]}, statuses[report_slot], keyframes[report_slot]};
    assign compressed_bytes = sizes[decoder_slot];
    assign decoder_start = !clk_reset && states[decoder_slot] == QUEUED &&
                           statuses[decoder_slot] == FRAME_OK && !recovery_required && !candidate_busy && decoder_ready;
    assign encoder_start = !clk_reset && states[encoder_slot] == RAW &&
                           statuses[encoder_slot] == FRAME_OK && !recovery_required && encoder_ready;
    assign encoder_bank = raw_banks[encoder_slot];

    always_ff @(posedge clk) begin
        if (reset) begin
            states[0] <= FREE;
            states[1] <= FREE;
            admit_slot <= 0;
            decoder_slot <= 0;
            encoder_slot <= 0;
            report_slot <= 0;
            clear_context <= 0;
            phase <= 0;
        end else begin
            clear_context <= 0;
            if (release_valid && states[release_slot] == LEASED && release_tag == tags[release_slot])
                states[release_slot] <= FREE;
            if (take_command) begin
                states[admit_slot] <= QUEUED;
                tags[admit_slot] <= command.tag;
                sizes[admit_slot] <= command.input_length[16:0];
                statuses[admit_slot] <= descriptor_valid ? FRAME_OK : BAD_BUFFER;
                lengths[admit_slot] <= 0;
                keyframes[admit_slot] <= 0;
                admit_slot <= !admit_slot;
                if (force_keyframe && descriptor_valid && phase != 0) begin
                    clear_context <= 1;
                    phase <= 0;
                end
            end
            if (decoder_start) begin
                states[decoder_slot] <= DECODING;
            end else if (states[decoder_slot] == QUEUED && (statuses[decoder_slot] != FRAME_OK || recovery_required)) begin
                states[decoder_slot] <= RAW;
                if (statuses[decoder_slot] == FRAME_OK)
                    statuses[decoder_slot] <= DEPENDENCY_FAILED;
                decoder_slot <= !decoder_slot;
            end else if (states[decoder_slot] == DECODING && decoder_done) begin
                states[decoder_slot] <= RAW;
                raw_banks[decoder_slot] <= committed_bank;
                if (decoder_status != 0)
                    statuses[decoder_slot] <= {2'b10, decoder_status[5:0]};
                else if (recovery_required || !reference_valid)
                    statuses[decoder_slot] <= DEPENDENCY_FAILED;
                decoder_slot <= !decoder_slot;
            end
            if (encoder_start) begin
                states[encoder_slot] <= ENCODING;
            end else if (states[encoder_slot] == RAW && (statuses[encoder_slot] != FRAME_OK || recovery_required)) begin
                states[encoder_slot] <= FINISHED;
                if (statuses[encoder_slot] == FRAME_OK)
                    statuses[encoder_slot] <= DEPENDENCY_FAILED;
                encoder_slot <= !encoder_slot;
            end else if (states[encoder_slot] == ENCODING && encoder_done) begin
                states[encoder_slot] <= FINISHED;
                if (encoder_status == 0) begin
                    lengths[encoder_slot] <= encoded_bytes;
                    keyframes[encoder_slot] <= phase == 0;
                    phase <= phase == 2 ? 0 : phase + 1'b1;
                end else begin
                    statuses[encoder_slot] <= {2'b10, encoder_status[5:0]};
                end
                encoder_slot <= !encoder_slot;
            end
            if (result_valid) begin
                states[report_slot] <= statuses[report_slot] == FRAME_OK ? LEASED : FREE;
                report_slot <= !report_slot;
            end
        end
    end
endmodule
