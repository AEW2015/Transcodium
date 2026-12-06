module bytes_packet #(
    parameter int WIDTH = 256,
    parameter int TAG_WIDTH = 64,
    localparam int LANES = WIDTH / 8,
    localparam int COUNT_WIDTH = $clog2(LANES + 1)
) (
    input  logic                 clk,
    input  logic                 reset,
    input  logic                 byte_valid,
    output logic                 byte_ready,
    input  logic [7:0]           byte_data,
    input  logic                 byte_last,
    input  logic [TAG_WIDTH-1:0] byte_tag,
    output logic                 beat_valid,
    input  logic                 beat_ready,
    output logic [WIDTH-1:0]     beat_data,
    output logic [LANES-1:0]     beat_keep,
    output logic                 beat_last,
    output logic [TAG_WIDTH-1:0] beat_tag
);
    localparam int INDEX_WIDTH = (LANES > 1) ? $clog2(LANES) : 1;
    logic [COUNT_WIDTH-1:0] count;
    logic [INDEX_WIDTH-1:0] index;

    assign byte_ready = !beat_valid || beat_ready;
    assign index = beat_valid ? '0 : INDEX_WIDTH'(count);

    always_ff @(posedge clk) begin
        if (reset) begin
            beat_valid <= 1'b0;
            beat_keep <= '0;
            beat_last <= 1'b0;
            count <= '0;
        end else if (byte_ready) begin
            if (beat_valid) begin
                beat_valid <= 1'b0;
                beat_keep <= '0;
                count <= '0;
            end
            if (byte_valid) begin
                if (index == 0)
                    beat_tag <= byte_tag;
                beat_data[8*index +: 8] <= byte_data;
                beat_keep[index] <= 1'b1;
                count <= COUNT_WIDTH'(index) + 1'b1;
                beat_last <= byte_last;
                beat_valid <= byte_last || index == INDEX_WIDTH'(LANES-1);
            end
        end
    end
endmodule
