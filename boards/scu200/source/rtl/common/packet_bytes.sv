module packet_bytes #(
    parameter int WIDTH = 256,
    parameter int TAG_WIDTH = 64,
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
    output logic [TAG_WIDTH-1:0] byte_tag
);
    logic [WIDTH-1:0] data_q;
    logic [LANES-1:0] keep_q;
    logic last_q;
    logic final_lane;

    // The packet queue validates nonempty, contiguous keep before this adapter.
    assign byte_valid = keep_q[0];
    assign byte_data = data_q[7:0];
    assign final_lane = (keep_q >> 1) == 0;
    assign byte_last = byte_valid && last_q && final_lane;
    assign beat_ready = !byte_valid || (byte_ready && final_lane);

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
            data_q <= data_q >> 8;
            keep_q <= keep_q >> 1;
        end
    end
endmodule
