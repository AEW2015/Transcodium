// One progressive Intra16 4:2:0 residual on a continuous CABAC command stream.
module avc_cabac_i16_macroblock420 (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [3:0] luma_pattern,
    input  logic [1:0] chroma_pattern,
    input  logic left_available, left_pcm, left_i16, left_luma_dc_coded,
    input  logic top_available, top_pcm, top_i16, top_luma_dc_coded,
    input  logic [3:0] left_luma_ac_coded, top_luma_ac_coded,
    input  logic [1:0] left_chroma_dc_coded, top_chroma_dc_coded,
    input  logic [3:0] left_chroma_ac_coded, top_chroma_ac_coded,

    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,

    output logic block_valid,
    input  logic block_ready,
    output logic [4:0] block_index,
    output logic block_coded,
    output logic [15:0] block_significant,
    output logic [255:0] block_levels,
    output logic block_last, block_error
);
    typedef enum logic [2:0] {LUMA_DC, LUMA_AC, CHROMA, IDLE, RECOVER} phase_t;
    localparam logic [1:0] DC_WORKER = 2'(LUMA_DC), AC_WORKER = 2'(LUMA_AC), CHROMA_WORKER = 2'(CHROMA);
    phase_t phase;
    logic active, start, reset_submodules;
    logic [1:0] owner;
    logic [2:0] worker_ready, request_valid, response_ready, result_valid, result_last, result_error, result_coded;
    logic [1:0] request_mode[3];
    logic [8:0] request_context[3];
    logic [4:0] result_index[3];
    logic [3:0] luma_ac_index, chroma_index;
    logic [15:0] result_significant[3];
    logic [255:0] result_levels[3];

    assign reset_submodules = rst || phase == RECOVER;
    assign active = !rst && phase < IDLE;
    assign owner = phase[1:0];
    assign start_ready = !rst && phase == IDLE && (&worker_ready);
    assign start = start_valid && start_ready;
    assign bin_req_valid = active && request_valid[owner];
    assign bin_req_mode = active ? request_mode[owner] : '0;
    assign bin_req_context = active ? request_context[owner] : '0;
    assign bin_rsp_ready = active && response_ready[owner];
    assign block_valid = active && result_valid[owner];
    assign block_index = active ? result_index[owner] : '0;
    assign block_coded = active && result_coded[owner];
    assign block_significant = active ? result_significant[owner] : '0;
    assign block_levels = active ? result_levels[owner] : '0;
    assign block_last = block_error || (phase == CHROMA && result_last[CHROMA_WORKER]);
    assign block_error = active && result_error[owner];
    assign result_last[DC_WORKER] = 1'b1;
    assign result_index[DC_WORKER] = 5'd0;
    assign result_index[AC_WORKER] = 5'd1 + 5'(luma_ac_index);
    assign result_index[CHROMA_WORKER] = 5'd17 + 5'(chroma_index);
    assign result_significant[AC_WORKER][15] = 1'b0;
    assign result_significant[CHROMA_WORKER][15] = 1'b0;

    avc_cabac_i16_luma_dc dc (
        .clk, .rst(reset_submodules), .start_valid(start), .start_ready(worker_ready[DC_WORKER]),
        .left_available, .left_pcm, .left_i16, .left_dc_coded(left_luma_dc_coded),
        .top_available, .top_pcm, .top_i16, .top_dc_coded(top_luma_dc_coded),
        .bin_req_valid(request_valid[DC_WORKER]), .bin_req_ready(phase == LUMA_DC && bin_req_ready),
        .bin_req_mode(request_mode[DC_WORKER]), .bin_req_context(request_context[DC_WORKER]),
        .bin_rsp_valid(phase == LUMA_DC && bin_rsp_valid), .bin_rsp_ready(response_ready[DC_WORKER]),
        .bin_rsp_value, .bin_rsp_error, .block_valid(result_valid[DC_WORKER]), .block_ready(phase == LUMA_DC && block_ready),
        .block_coded(result_coded[DC_WORKER]), .block_significant(result_significant[DC_WORKER]),
        .block_levels(result_levels[DC_WORKER]), .block_error(result_error[DC_WORKER])
    );
    avc_cabac_i16_luma_ac ac (
        .clk, .rst(reset_submodules), .start_valid(start), .start_ready(worker_ready[AC_WORKER]), .coded_pattern(luma_pattern),
        .left_available, .left_pcm, .top_available, .top_pcm, .left_coded(left_luma_ac_coded), .top_coded(top_luma_ac_coded),
        .bin_req_valid(request_valid[AC_WORKER]), .bin_req_ready(phase == LUMA_AC && bin_req_ready),
        .bin_req_mode(request_mode[AC_WORKER]), .bin_req_context(request_context[AC_WORKER]),
        .bin_rsp_valid(phase == LUMA_AC && bin_rsp_valid), .bin_rsp_ready(response_ready[AC_WORKER]),
        .bin_rsp_value, .bin_rsp_error, .block_valid(result_valid[AC_WORKER]), .block_ready(phase == LUMA_AC && block_ready),
        .block_index(luma_ac_index), .block_coded(result_coded[AC_WORKER]), .block_significant(result_significant[AC_WORKER][14:0]),
        .block_levels(result_levels[AC_WORKER]), .block_last(result_last[AC_WORKER]), .block_error(result_error[AC_WORKER])
    );
    avc_cabac_chroma420_residual chroma (
        .clk, .rst(reset_submodules), .start_valid(start), .start_ready(worker_ready[CHROMA_WORKER]), .coded_pattern(chroma_pattern),
        .left_available, .left_pcm, .top_available, .top_pcm, .left_dc_coded(left_chroma_dc_coded),
        .top_dc_coded(top_chroma_dc_coded), .left_ac_coded(left_chroma_ac_coded), .top_ac_coded(top_chroma_ac_coded),
        .bin_req_valid(request_valid[CHROMA_WORKER]), .bin_req_ready(phase == CHROMA && bin_req_ready),
        .bin_req_mode(request_mode[CHROMA_WORKER]), .bin_req_context(request_context[CHROMA_WORKER]),
        .bin_rsp_valid(phase == CHROMA && bin_rsp_valid), .bin_rsp_ready(response_ready[CHROMA_WORKER]),
        .bin_rsp_value, .bin_rsp_error, .block_valid(result_valid[CHROMA_WORKER]), .block_ready(phase == CHROMA && block_ready),
        .block_index(chroma_index), .block_coded(result_coded[CHROMA_WORKER]), .block_significant(result_significant[CHROMA_WORKER][14:0]),
        .block_levels(result_levels[CHROMA_WORKER]), .block_last(result_last[CHROMA_WORKER]), .block_error(result_error[CHROMA_WORKER])
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
        end else if (start) begin
            phase <= LUMA_DC;
        end else if (phase == RECOVER) begin
            phase <= IDLE;
        end else if (block_valid && block_ready && result_last[owner]) begin
            if (block_error) phase <= RECOVER;
            else case (phase)
                LUMA_DC: phase <= LUMA_AC;
                LUMA_AC: phase <= CHROMA;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
