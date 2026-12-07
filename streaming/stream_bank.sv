module stream_bank #(
    parameter int LANES = 4
) (
    input  logic clk, rst,
    input  logic [LANES-1:0] request_valid,
    output logic [LANES-1:0] request_ready, rejected,
    input  logic [3:0]  mode [LANES],
    input  logic [15:0] size [LANES], sequence_number [LANES], row [LANES], offset [LANES],
    input  logic [31:0] timestamp [LANES], stream_id [LANES], extra [LANES],
    input  logic [6:0]  payload_type [LANES],
    input  logic [LANES-1:0] marker, frame_id,
    input  logic [LANES-1:0] input_valid, output_ready,
    output logic [LANES-1:0] input_ready, output_valid, output_first, output_last,
    input  logic [7:0] input_data [LANES],
    output logic [7:0] output_data [LANES]
);
    for (genvar lane = 0; lane < LANES; lane++) begin : streams
        stream_framer framer (
            .clk, .rst,
            .request_valid(request_valid[lane]), .request_ready(request_ready[lane]),
            .mode(mode[lane]), .size(size[lane]), .sequence_number(sequence_number[lane]),
            .timestamp(timestamp[lane]), .stream_id(stream_id[lane]), .extra(extra[lane]),
            .row(row[lane]), .offset(offset[lane]), .payload_type(payload_type[lane]),
            .marker(marker[lane]), .frame_id(frame_id[lane]), .rejected(rejected[lane]),
            .input_valid(input_valid[lane]), .input_ready(input_ready[lane]),
            .input_data(input_data[lane]), .output_valid(output_valid[lane]),
            .output_ready(output_ready[lane]), .output_data(output_data[lane]),
            .output_first(output_first[lane]), .output_last(output_last[lane])
        );
    end
endmodule
