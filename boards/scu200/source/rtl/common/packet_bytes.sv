module packet_bytes #(
    parameter int WIDTH = 256,
    parameter int TAG_WIDTH = 64,
    parameter bit PAIR_OUTPUT = 0,
    localparam int LANES = WIDTH / 8
) (
    input  logic                 clk,
    input  logic                 reset,
    input  logic                 beat_valid,
    output logic                 beat_ready,
    input  logic [WIDTH-1:0]     beat_data,
    input  logic [LANES-1:0]     beat_keep,
    input  logic                 beat_last,
    input  logic [TAG_WIDTH-1:0] beat_tag,
    output logic                 byte_valid,
    input  logic                 byte_ready,
    output logic [7:0]           byte_data,
    output logic                 byte_last,
    output logic                 second_valid, second_last,
    output logic [7:0]           second_data,
    input  logic                 pair_ready,
    output logic [TAG_WIDTH-1:0] byte_tag
);
    logic [WIDTH-1:0] data_q;
    logic [LANES-1:0] keep_q;
    logic last_q;
    wire final_lane = (keep_q >> 1) == 0;
    wire final_pair = (keep_q >> 2) == 0;
    wire take_pair = PAIR_OUTPUT && second_valid && pair_ready;

    // The packet queue validates nonempty, contiguous keep before this adapter.
    assign byte_valid = keep_q[0];
    assign byte_data = data_q[7:0];
    assign second_valid = PAIR_OUTPUT && byte_valid && keep_q[1];
    assign second_data = PAIR_OUTPUT ? data_q[15:8] : 8'd0;
    assign second_last = second_valid && final_pair && last_q;
    assign byte_last = byte_valid && last_q && final_lane;
    assign beat_ready = !byte_valid || (byte_ready && (take_pair ? final_pair : final_lane));

    always_ff @(posedge clk) begin
        if (reset) begin
            keep_q <= '0;
            last_q <= 1'b0;
        end else if (beat_valid && beat_ready) begin
            data_q <= beat_data;
            keep_q <= beat_keep;
            last_q <= beat_last;
            byte_tag <= beat_tag;
        end else if (byte_valid && byte_ready) begin
            data_q <= take_pair ? data_q >> 16 : data_q >> 8;
            keep_q <= take_pair ? keep_q >> 2 : keep_q >> 1;
        end
    end
endmodule
