// One row-aligned slice writer. Publication requires both a drained writer and
// a successful decoder completion. A writer failure still drains the decoder.
module avc_uhd_au0_surface #(
    parameter int WIDTH = 3840, HEIGHT = 2160,
    parameter int FIRST_MB_ROW = 0, MB_ROW_COUNT = 16
) (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [32:0] surface_base,
    input logic [15:0] surface_handle,
    input logic pixels_valid,
    output logic pixels_ready,
    input logic [15:0] pixels_address,
    input logic [1:0] pixels_plane,
    input logic [3:0] pixels_x, pixels_y,
    input logic pixels_size8,
    input logic [511:0] pixels,
    input logic pixels_last, pixels_error,
    input logic decoder_done_valid, decoder_done_error, decoder_positive_end,
    output logic decoder_done_ready,
    output logic awvalid,
    input logic awready,
    output logic [32:0] awaddr,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [32:0] done_base,
    output logic [15:0] done_handle,
    output logic writer_done_valid
);
    logic active, codec_finished, codec_error, start, finish_codec, abort_codec;
    logic writer_start_ready, writer_done_error, writer_done_ready;
    logic chunk_valid, chunk_ready, chunk_last, chunk_error;
    logic [3:0] chunk_index;
    logic [511:0] chunk_pixels;
    logic input_complete, adapter_error, intake_ready;

    assign start_ready = !active && writer_start_ready;
    assign start = start_valid && start_ready;
    assign pixels_ready = active && !codec_finished && intake_ready;
    assign decoder_done_ready = !reset && active && !codec_finished;
    assign finish_codec = decoder_done_ready && decoder_done_valid;
    assign abort_codec = finish_codec && (decoder_done_error || !decoder_positive_end || !input_complete);
    assign done_valid = !reset && active && writer_done_valid && codec_finished;
    assign done_error = writer_done_error || codec_error || adapter_error;
    assign writer_done_ready = done_valid && done_ready;

    always_ff @(posedge clk) begin
        if (reset || start) begin
            active <= start && !reset;
            codec_finished <= 0;
            codec_error <= 0;
        end else begin
            if (finish_codec) begin
                codec_finished <= 1;
                codec_error <= abort_codec;
            end
            if (writer_done_ready) active <= 0;
        end
    end

    avc_uhd_i420_chunk_adapter #(.FIRST_MB(FIRST_MB_ROW * WIDTH / 16), .MACROBLOCKS(MB_ROW_COUNT * WIDTH / 16)) adapter (
        .clk, .reset, .start, .cancel(abort_codec), .discard(writer_done_valid),
        .pixels_valid(active && !codec_finished && pixels_valid), .pixels_ready(intake_ready),
        .pixels_address, .pixels_plane, .pixels_x, .pixels_y, .pixels_size8, .pixels, .pixels_last, .pixels_error,
        .chunk_valid, .chunk_ready, .chunk_index, .chunk_pixels, .chunk_last, .chunk_error, .input_complete, .adapter_error
    );

    avc_uhd_i420_store #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .FIRST_MB_ROW(FIRST_MB_ROW), .MB_ROW_COUNT(MB_ROW_COUNT)) writer (
        .clk, .reset, .start_valid(start), .start_ready(writer_start_ready), .surface_base, .surface_handle,
        .chunk_valid, .chunk_ready, .chunk_index, .chunk_pixels, .chunk_last, .chunk_error,
        .awvalid, .awready, .awaddr, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid,
        .done_valid(writer_done_valid), .done_ready(writer_done_ready), .done_error(writer_done_error), .done_base, .done_handle
    );

    // A writer terminal report cancels the held chunk. Until then, normal
    // data and an error token both obey the writer's backpressure.
    assert property (@(posedge clk) disable iff (reset)
        chunk_valid && !chunk_ready |=> writer_done_valid ||
        (chunk_valid && $stable({chunk_index, chunk_pixels, chunk_last, chunk_error})));
endmodule
