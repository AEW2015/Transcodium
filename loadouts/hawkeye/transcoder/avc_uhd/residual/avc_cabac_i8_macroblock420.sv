// Progressive Intra8 luma and common 4:2:0 chroma on one CABAC command stream.
module avc_cabac_i8_macroblock420 (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [3:0] luma_pattern,
    input logic [1:0] chroma_pattern,
    input logic left_available, left_pcm, top_available, top_pcm,
    input logic [1:0] left_chroma_dc_coded, top_chroma_dc_coded,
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
    output logic [3:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last, block_error
);
    typedef enum logic [1:0] {IDLE, LUMA, CHROMA, RECOVER} phase_t;
    phase_t phase;
    logic reset_workers, start, active, worker;
    logic [1:0] ready, request, response, valid, coded, last, failed;
    logic [1:0] mode[2];
    logic [8:0] ctx[2];
    logic [1:0] luma_index;
    logic [3:0] chroma_index;
    logic [63:0] luma_significant;
    logic [14:0] chroma_significant;
    logic [1023:0] luma_levels;
    logic [255:0] chroma_levels;

    assign reset_workers = rst || phase == RECOVER;
    assign start_ready = !rst && phase == IDLE && (&ready);
    assign start = start_valid && start_ready;
    assign active = !rst && (phase == LUMA || phase == CHROMA);
    assign worker = phase == CHROMA;
    assign bin_req_valid = active && request[worker];
    assign bin_req_mode = mode[worker];
    assign bin_req_context = ctx[worker];
    assign bin_rsp_ready = active && response[worker];
    assign block_valid = active && valid[worker];
    assign block_index = worker ? 4'd4 + chroma_index : {2'b0, luma_index};
    assign block_coded = coded[worker];
    assign block_significant = worker ? {49'd0, chroma_significant} : luma_significant;
    assign block_levels = worker ? {768'd0, chroma_levels} : luma_levels;
    assign block_last = block_error || (worker && last[1]);
    assign block_error = active && failed[worker];

    avc_cabac_luma8_residual luma (
        .clk, .rst(reset_workers), .start_valid(start), .start_ready(ready[0]), .coded_pattern(luma_pattern),
        .bin_req_valid(request[0]), .bin_req_ready(phase == LUMA && bin_req_ready), .bin_req_mode(mode[0]),
        .bin_req_context(ctx[0]), .bin_rsp_valid(phase == LUMA && bin_rsp_valid), .bin_rsp_ready(response[0]),
        .bin_rsp_value, .bin_rsp_error, .block_valid(valid[0]), .block_ready(phase == LUMA && block_ready),
        .block_index(luma_index), .block_coded(coded[0]), .block_significant(luma_significant),
        .block_levels(luma_levels), .block_last(last[0]), .block_error(failed[0])
    );

    avc_cabac_chroma420_residual chroma (
        .clk, .rst(reset_workers), .start_valid(start), .start_ready(ready[1]), .coded_pattern(chroma_pattern),
        .left_available, .left_pcm, .top_available, .top_pcm,
        .left_dc_coded(left_chroma_dc_coded), .top_dc_coded(top_chroma_dc_coded),
        .left_ac_coded(left_chroma_ac_coded), .top_ac_coded(top_chroma_ac_coded),
        .bin_req_valid(request[1]), .bin_req_ready(phase == CHROMA && bin_req_ready), .bin_req_mode(mode[1]),
        .bin_req_context(ctx[1]), .bin_rsp_valid(phase == CHROMA && bin_rsp_valid), .bin_rsp_ready(response[1]),
        .bin_rsp_value, .bin_rsp_error, .block_valid(valid[1]), .block_ready(phase == CHROMA && block_ready),
        .block_index(chroma_index), .block_coded(coded[1]), .block_significant(chroma_significant),
        .block_levels(chroma_levels), .block_last(last[1]), .block_error(failed[1])
    );

    always_ff @(posedge clk) begin
        if (rst) phase <= IDLE;
        else if (start) phase <= LUMA;
        else if (phase == RECOVER) phase <= IDLE;
        else if (block_valid && block_ready && last[worker]) begin
            if (block_error) phase <= RECOVER;
            else if (phase == LUMA) phase <= CHROMA;
            else phase <= IDLE;
        end
    end
endmodule
