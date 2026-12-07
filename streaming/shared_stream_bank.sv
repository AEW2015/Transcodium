module shared_stream_bank #(
    parameter int LANES = 4,
    localparam int LANE_BITS = LANES > 1 ? $clog2(LANES) : 1
) (
    input  logic                 clk, rst,
    input  logic [LANES-1:0]      request_valid,
    output logic [LANES-1:0]      request_ready, rejected,
    input  logic [LANES*4-1:0]    mode,
    input  logic [LANES*16-1:0]   size, sequence_number, row, offset,
    input  logic [LANES*32-1:0]   timestamp, stream_id, extra,
    input  logic [LANES*7-1:0]    payload_type,
    input  logic [LANES-1:0]      marker, frame_id, input_valid,
    output logic [LANES-1:0]      input_ready,
    input  logic [LANES*8-1:0]    input_data,
    output logic                 out_valid,
    input  logic                 out_ready,
    output logic [7:0]           out_data,
    output logic                 out_first, out_last,
    output logic [LANE_BITS-1:0] out_lane
);
    logic [LANES-1:0] lane_ready, lane_valid, lane_first, lane_last;
    logic [LANES*8-1:0] lane_data;

    for (genvar lane = 0; lane < LANES; lane++) begin : streams
        stream_framer framer (
            .clk, .rst,
            .request_valid(request_valid[lane]), .request_ready(request_ready[lane]),
            .mode(mode[4*lane +: 4]), .size(size[16*lane +: 16]),
            .sequence_number(sequence_number[16*lane +: 16]), .timestamp(timestamp[32*lane +: 32]),
            .stream_id(stream_id[32*lane +: 32]), .extra(extra[32*lane +: 32]),
            .row(row[16*lane +: 16]), .offset(offset[16*lane +: 16]),
            .payload_type(payload_type[7*lane +: 7]), .marker(marker[lane]), .frame_id(frame_id[lane]),
            .rejected(rejected[lane]), .input_valid(input_valid[lane]), .input_ready(input_ready[lane]),
            .input_data(input_data[8*lane +: 8]), .output_valid(lane_valid[lane]),
            .output_ready(lane_ready[lane]), .output_data(lane_data[8*lane +: 8]),
            .output_first(lane_first[lane]), .output_last(lane_last[lane])
        );
    end

    packet_arbiter #(.LANES(LANES)) egress (
        .clk, .rst, .lane_valid, .lane_ready, .lane_first, .lane_last, .lane_data,
        .out_valid, .out_ready, .out_data, .out_first, .out_last, .out_lane
    );
endmodule
