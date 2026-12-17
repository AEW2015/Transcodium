`timescale 1ns/1ps
// Diagnostic replay top. Replace the camera frontend and connect the downstream
// CPR8 stream to the cam8 result transport. Clock all logic at 187.5 MHz.
// The host must preload the contiguous clip and keep slots immutable while
// running. Hold frame_count (1..256) constant for the session. Use a global
// AXI reset or let the outstanding read drain before resetting this block.
module cam8_ddr (
    input logic clk, reset, calibrated, request_valid, request_last,
    input logic [8:0] frame_count,
    output wire request_ready,
    output wire [7:0] slot,
    output wire fault, underflow, protocol_fault, missed_deadline,
    output wire arvalid, input logic arready, output wire [63:0] araddr,
    output wire [7:0] arlen, output wire [2:0] arsize, output wire [1:0] arburst,
    output wire rready, input logic rvalid, rlast,
    input logic [1:0] rresp, input logic [255:0] rdata,
    output wire byte_valid, byte_last, byte_key, output wire [67:0] byte_data,
    input logic byte_ready
`ifdef CAM8_SKIP_BLANKING
    ,input logic skip_idle
`endif
);
    localparam int PERIOD = 6250000;
    logic [22:0] wait_count;
    logic [63:0] now_ticks, issue_ticks;
    logic [7:0] next_slot;
    logic running, late, invalid;
    wire capture_open, read_ready, word_ready;
    wire read_fault, error;
    wire word_valid, word_sof, word_eol;
    wire [31:0] word_data;
    wire [63:0] word_frame_id, word_capture_ticks;
    wire in_valid, in_sof, in_eol, in_fault, in_ready, pixel_ready, pixel_valid;
    wire source_good, source_ready, source_valid;
    wire [31:0] in_data, pixel_data;
    wire [63:0] source_frame_id, source_capture_ticks;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;
    wire legal_count = frame_count != 0 && frame_count <= 9'd256;
    assign fault = invalid || read_fault || error;
    assign missed_deadline = late;
    assign slot = next_slot;
    assign request_ready = !reset && calibrated && legal_count && !fault &&
                           !running && wait_count == 0 && capture_open && word_ready && read_ready;
    wire start = request_ready && request_valid && request_last;
    wire retire = byte_valid && byte_ready && byte_last;
    // A missed deadline is sticky telemetry. Stall until the previous pair
    // retires instead of changing slots or silently dropping a frame.
    always_ff @(posedge clk) begin
        if (reset) begin
            wait_count <= 0;
            running <= 0;
            late <= 0;
            invalid <= 0;
            next_slot <= 0;
            now_ticks <= 0;
            issue_ticks <= 0;
        end else begin
            now_ticks <= now_ticks + 1'b1;
            if (wait_count != 0) wait_count <= wait_count - 1'b1;
            if (running && wait_count == 0) late <= 1;
            if (request_valid && (!legal_count || (request_ready && !request_last))) invalid <= 1;
            if (start) begin
                issue_ticks <= now_ticks;
                wait_count <= 23'(PERIOD-1);
                running <= 1;
                next_slot <= {1'b0,next_slot} + 9'd1 >= frame_count ? 0 : next_slot + 1'b1;
            end
            if (retire) begin
                running <= 0;
`ifdef CAM8_SKIP_BLANKING
                // The testbench can elide the idle clocks after a complete
                // packet. Retain the exact logical issue time of the next frame.
                if (skip_idle && wait_count != 0) begin
                    now_ticks <= now_ticks + 64'(wait_count);
                    wait_count <= 0;
                end
`endif
            end
        end
    end
    cam8_playback playback (
        .frame_index(next_slot), .ready(read_ready), .busy(), .done(), .fault(read_fault), .*
    );
    // The replay descriptor's issue time replaces the camera SOF timestamp.
    // Unlike a live sensor, a memory source can wait on the full indication.
    // Keep the head word and its framing stable until there is room.
    wire full, empty, wr_busy, rd_busy;
    assign source_frame_id = word_frame_id;
    assign source_capture_ticks = issue_ticks;
    assign word_ready = !reset && !full && !wr_busy;
    assign in_valid = !reset && !empty && !rd_busy;
    assign in_fault = read_fault;
    xpm_fifo_sync #(
        .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(4096),
        .WRITE_DATA_WIDTH(34), .READ_DATA_WIDTH(34),
        .READ_MODE("fwft"), .FIFO_READ_LATENCY(0), .USE_ADV_FEATURES("0000")
    ) input_words (
        .wr_clk(clk), .rst(reset), .wr_en(word_valid && word_ready),
        .din({word_sof,word_eol,word_data}), .full, .wr_rst_busy(wr_busy),
        .rd_en(in_valid && in_ready), .empty, .rd_rst_busy(rd_busy),
        .dout({in_sof,in_eol,in_data}), .sleep(1'b0),
        .injectsbiterr(1'b0), .injectdbiterr(1'b0)
    );
    imx477_av1_source source (.*);
    stream_pair pair (.pattern(1'b0), .*);
endmodule
