`timescale 1ns/1ps

// One queued PCIe input packet requests the next complete camera frame.
// The camera video and codec use the same clock. The FIFO absorbs bursts
// from CSI-2 while the planar source writer stalls.
module imx477_av1_request #(
    parameter int HEIGHT = 1080,
    parameter int TIMEOUT_CYCLES = 12500000
) (
    input logic clk, reset, capture_open,
    input logic request_valid, request_last,
    output logic request_ready,
    input logic word_valid, word_sof, word_eol, camera_fault,
    input logic [31:0] word_data,
    input logic [63:0] word_frame_id, word_capture_ticks,
    output logic [63:0] source_frame_id, source_capture_ticks,
    output logic in_valid, in_sof, in_eol, in_fault,
    output logic [31:0] in_data,
    input logic in_ready,
    input logic source_retired,
    output logic request_error
);
    typedef enum logic [1:0] {IDLE, WAIT_SOF, STREAM, DRAIN} state_t;
    state_t state;
    logic [10:0] row;
    logic [$clog2(TIMEOUT_CYCLES+1)-1:0] timer;
    logic full, empty, write_busy, read_busy;
    logic [33:0] queued;
    wire selected_word = word_valid && ((state == WAIT_SOF && word_sof) || state == STREAM);
    wire fault_now = selected_word && (camera_fault || full || write_busy ||
                                      (state == STREAM && word_sof));
    wire push = !reset && selected_word && !fault_now;
    wire pop = !empty && !read_busy && in_ready && !reset;

    assign request_ready = !reset && state == IDLE && capture_open && !write_busy && !read_busy;
    assign in_valid = !reset && !empty && !read_busy;
    assign {in_sof, in_eol, in_data} = queued;
    assign in_fault = 0;

    // An incomplete frame is never submitted to the encoder. A fault in the
    // active request is returned through the existing PCIe recovery path.
    xpm_fifo_sync #(
        .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(4096),
        .WRITE_DATA_WIDTH(34), .READ_DATA_WIDTH(34),
        .READ_MODE("fwft"), .FIFO_READ_LATENCY(0), .USE_ADV_FEATURES("0000")
    ) input_words (
        .wr_clk(clk), .rst(reset), .wr_en(push), .din({word_sof,word_eol,word_data}),
        .full, .wr_rst_busy(write_busy), .rd_en(pop), .dout(queued), .empty,
        .rd_rst_busy(read_busy), .sleep(1'b0), .injectsbiterr(1'b0), .injectdbiterr(1'b0)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            row <= 0;
            timer <= 0;
            request_error <= 0;
            source_frame_id <= 0;
            source_capture_ticks <= 0;
        end else begin
            if (state == WAIT_SOF || state == STREAM) begin
                if (fault_now || timer == $bits(timer)'(TIMEOUT_CYCLES)) begin
                    request_error <= 1;
                    state <= DRAIN;
                end else begin
                    timer <= timer + 1'b1;
                    if (push) begin
                        if (word_sof) begin
                            source_frame_id <= word_frame_id;
                            source_capture_ticks <= word_capture_ticks;
                        end
                        if (word_eol && row == 11'(HEIGHT-1)) state <= DRAIN;
                        else state <= STREAM;
                        if (word_eol) row <= row + 1'b1;
                    end
                end
            end else if (state == IDLE && request_valid && request_ready && request_last) begin
                row <= 0;
                timer <= 0;
                state <= WAIT_SOF;
            end else if (state == DRAIN && source_retired && !request_error) begin
                state <= IDLE;
            end
        end
    end
endmodule
