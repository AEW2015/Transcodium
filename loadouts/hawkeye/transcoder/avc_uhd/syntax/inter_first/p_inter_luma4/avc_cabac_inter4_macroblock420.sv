// Native CABAC 4x4 inter luma residual followed by 4:2:0 chroma residuals.
module avc_cabac_inter4_macroblock420 (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [3:0] luma_pattern, left_luma_coded, top_luma_coded,
    input logic [1:0] chroma_pattern, left_chroma_dc_coded, top_chroma_dc_coded,
    input logic [3:0] left_chroma_ac_coded, top_chroma_ac_coded,
    output logic bin_req_valid,
    input logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input logic bin_rsp_value, bin_rsp_error,
    output logic block_valid,
    input logic block_ready,
    output logic [4:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last, block_error
);
    typedef enum logic [1:0] {IDLE, LUMA, CHROMA, RECOVER} phase_t;
    phase_t phase;
    logic start, active, worker, reset_workers;
    logic [1:0] ready, requests, responses, valid, coded, last, errors;
    logic [1:0] mode[2];
    logic [8:0] context_index[2];
    logic [3:0] index[2];
    logic [15:0] luma_mask;
    logic [14:0] chroma_mask;
    logic [255:0] levels[2];

    assign reset_workers = rst || phase == RECOVER;
    assign start_ready = !rst && phase == IDLE && (&ready);
    assign start = start_valid && start_ready;
    assign active = !rst && (phase == LUMA || phase == CHROMA);
    assign worker = phase == CHROMA;
    assign bin_req_valid = active && requests[worker];
    assign bin_req_mode = mode[worker];
    assign bin_req_context = context_index[worker];
    assign bin_rsp_ready = active && responses[worker];
    assign block_valid = active && valid[worker];
    assign block_index = worker ? 5'd16 + {1'b0, index[1]} : {1'b0, index[0]};
    assign block_coded = coded[worker];
    assign block_significant = worker ? {49'd0, chroma_mask} : {48'd0, luma_mask};
    assign block_levels = {768'd0, levels[worker]};
    assign block_error = active && errors[worker];
    assign block_last = block_error || (worker && last[1]);

    avc_cabac_inter_luma4 luma (
        .clk, .rst(reset_workers), .start_valid(start), .start_ready(ready[0]), .coded_pattern(luma_pattern),
        .left_coded(left_luma_coded), .top_coded(top_luma_coded),
        .bin_req_valid(requests[0]), .bin_req_ready(phase == LUMA && bin_req_ready),
        .bin_req_mode(mode[0]), .bin_req_context(context_index[0]),
        .bin_rsp_valid(phase == LUMA && bin_rsp_valid), .bin_rsp_ready(responses[0]), .bin_rsp_value, .bin_rsp_error,
        .block_valid(valid[0]), .block_ready(phase == LUMA && block_ready), .block_index(index[0]),
        .block_coded(coded[0]), .block_significant(luma_mask), .block_levels(levels[0]),
        .block_last(last[0]), .block_error(errors[0])
    );

    avc_cabac_chroma420_residual chroma (
        .clk, .rst(reset_workers), .start_valid(start), .start_ready(ready[1]), .coded_pattern(chroma_pattern),
        // The caller supplies effective flags for inter neighbors, including unavailable neighbors.
        .left_available(1'b1), .left_pcm(1'b0), .top_available(1'b1), .top_pcm(1'b0),
        .left_dc_coded(left_chroma_dc_coded), .top_dc_coded(top_chroma_dc_coded),
        .left_ac_coded(left_chroma_ac_coded), .top_ac_coded(top_chroma_ac_coded),
        .bin_req_valid(requests[1]), .bin_req_ready(phase == CHROMA && bin_req_ready),
        .bin_req_mode(mode[1]), .bin_req_context(context_index[1]),
        .bin_rsp_valid(phase == CHROMA && bin_rsp_valid), .bin_rsp_ready(responses[1]), .bin_rsp_value, .bin_rsp_error,
        .block_valid(valid[1]), .block_ready(phase == CHROMA && block_ready), .block_index(index[1]),
        .block_coded(coded[1]), .block_significant(chroma_mask), .block_levels(levels[1]),
        .block_last(last[1]), .block_error(errors[1])
    );

    always_ff @(posedge clk) begin
        if (rst) phase <= IDLE;
        else case (phase)
            IDLE: if (start) phase <= LUMA;
            LUMA: if (block_valid && block_ready && last[0]) phase <= block_error ? RECOVER : CHROMA;
            CHROMA: if (block_valid && block_ready && last[1]) phase <= block_error ? RECOVER : IDLE;
            RECOVER: phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
