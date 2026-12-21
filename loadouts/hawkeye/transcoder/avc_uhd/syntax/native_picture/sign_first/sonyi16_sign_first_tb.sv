module sonyi16_sign_first_tb (
    input  logic clk, rst,
    input  logic [1:0] variant,
    input  logic in_valid,
    output logic in_ready,
    input  logic [7:0] in_tag,
    input  logic [4:0] in_eq1, in_gt1,
    input  logic next_valid,
    output logic bin_req_valid,
    input  logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input  logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input  logic bin_rsp_value, bin_rsp_error,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_tag,
    output logic out_error,
    output logic signed [15:0] out_level
);
    logic [3:0] input_ready, request_valid, response_ready, result_valid, error;
    logic [1:0] mode [4];
    logic [8:0] context_index [4];
    logic [7:0] tag [4];
    logic signed [15:0] level [4];

    assign in_ready = input_ready[variant];
    assign bin_req_valid = request_valid[variant];
    assign bin_req_mode = mode[variant];
    assign bin_req_context = context_index[variant];
    assign bin_rsp_ready = response_ready[variant];
    assign out_valid = result_valid[variant];
    assign out_tag = tag[variant];
    assign out_error = error[variant];
    assign out_level = level[variant];

    for (genvar lane = 0; lane < 4; lane++) begin : lane_test
        wire selected = variant == 2'(lane);
        if (lane < 2) begin : candidate
            avc_cabac_i16_chain_level #(.TAG_BITS(8), .CATEGORY1_AC(lane % 2 == 1)) unit (
                .clk, .rst, .in_valid(in_valid && selected), .in_ready(input_ready[lane]), .in_tag, .in_eq1,
                .in_gt1, .next_valid, .bin_req_valid(request_valid[lane]), .bin_req_ready(bin_req_ready && selected),
                .bin_req_mode(mode[lane]), .bin_req_context(context_index[lane]),
                .bin_rsp_valid(bin_rsp_valid && selected), .bin_rsp_ready(response_ready[lane]),
                .bin_rsp_value, .bin_rsp_error, .out_valid(result_valid[lane]), .out_ready(out_ready && selected),
                .out_tag(tag[lane]), .out_error(error[lane]), .out_level(level[lane])
            );
        end else begin : control
            avc_cabac_i16_dc_level #(.TAG_BITS(8), .CATEGORY1_AC(lane % 2 == 1)) unit (
                .clk, .rst, .in_valid(in_valid && selected), .in_ready(input_ready[lane]), .in_tag, .in_eq1,
                .in_gt1, .bin_req_valid(request_valid[lane]), .bin_req_ready(bin_req_ready && selected),
                .bin_req_mode(mode[lane]), .bin_req_context(context_index[lane]),
                .bin_rsp_valid(bin_rsp_valid && selected), .bin_rsp_ready(response_ready[lane]),
                .bin_rsp_value, .bin_rsp_error, .out_valid(result_valid[lane]), .out_ready(out_ready && selected),
                .out_tag(tag[lane]), .out_error(error[lane]), .out_level(level[lane])
            );
        end
    end
endmodule
