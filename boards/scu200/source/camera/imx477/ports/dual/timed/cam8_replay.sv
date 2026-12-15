`timescale 1ns/1ps
// Simulation-only first-word fall-through queue. Count actual outstanding
// Y0/Cb/Y1/Cr words, retaining SOF and EOL. Ignore vendor reset pipelines.
module xpm_fifo_sync #(
    parameter FIFO_MEMORY_TYPE = "block", FIFO_WRITE_DEPTH = 1024,
              WRITE_DATA_WIDTH = 34, READ_DATA_WIDTH = 34, READ_MODE = "fwft",
              FIFO_READ_LATENCY = 0, USE_ADV_FEATURES = "0000"
) (
    input wire wr_clk, rst, wr_en, rd_en, sleep, injectsbiterr, injectdbiterr,
    input wire [33:0] din,
    output wire full, wr_rst_busy, rd_rst_busy, empty,
    output wire [33:0] dout
);
`ifdef TEST_DEPTH
    localparam int DEPTH = `TEST_DEPTH;
`else
    localparam int DEPTH = FIFO_WRITE_DEPTH;
`endif
    localparam int A = $clog2(DEPTH);
    logic [33:0] memory [0:DEPTH-1];
    logic [A-1:0] wr, rd;
    logic [A:0] count;
    assign full = count[A];
    assign empty = count == 0;
    assign wr_rst_busy = 0;
    assign rd_rst_busy = 0;
    assign dout = memory[rd];
    initial begin
        if (READ_MODE != "fwft" || FIFO_READ_LATENCY != 0 ||
            WRITE_DATA_WIDTH != 34 || READ_DATA_WIDTH != 34 || DEPTH != (1<<A))
            $fatal(1,"Unsupported camera FIFO configuration");
    end
    always_ff @(posedge wr_clk) begin
        if (rst) begin
            count <= 0;
            wr <= 0;
            rd <= 0;
        end else begin
            if ((full && wr_en) || (empty && rd_en)) $fatal(1,"Illegal FIFO access");
            if (wr_en) begin
                memory[wr] <= din;
                wr <= wr + 1'b1;
            end
            if (rd_en) rd <= rd + 1'b1;
            count <= count + (A+1)'(wr_en) - (A+1)'(rd_en);
        end
    end
endmodule

module cam8_replay (
    input logic clk, reset, word_valid, word_sof, word_eol, byte_ready,
    input logic [31:0] word_data,
    input logic [63:0] word_frame_id, word_capture_ticks,
    output wire [31:0] count, depth,
    output wire request_error, error, overflow, stall_av1, stall_av2,
    output wire byte_valid, byte_last,
    output wire [67:0] byte_data
);
    wire in_valid, in_sof, in_eol, in_fault, in_ready, pixel_ready, pixel_valid;
    wire source_good, source_ready, source_valid, capture_open, request_ready, byte_key;
    wire [31:0] in_data, pixel_data;
    wire [63:0] source_frame_id, source_capture_ticks;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;

    imx477_av1_request #(.TIMEOUT_CYCLES(125000000)) requests (
        .request_valid(1'b1), .request_last(1'b1), .camera_fault(1'b0),
        .source_retired(source_valid && source_ready), .*
    );
    imx477_av1_source source (.*);
    stream_pair pair (.pattern(1'b0), .*);

    assign depth = requests.input_words.DEPTH;
    assign count = 32'(requests.input_words.count);
    assign overflow = requests.selected_word && requests.full;
    assign stall_av1 = pixel_valid && !pair.ready1;
    assign stall_av2 = pixel_valid && !pair.ready2;
endmodule
