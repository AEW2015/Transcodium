// Preserve the UHD DDR write fence while scaling an older reconstructed picture.
// Each logical slot reserves 16 MiB for one complete UHD I420 surface.
module avc_uhd_i420_downscale #(
    parameter int HANDLE_BITS = 16
) (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [8:0] surface_slot,
    input logic [HANDLE_BITS-1:0] surface_handle,
    input logic chunk_valid,
    output logic chunk_ready,
    input logic [3:0] chunk_index,
    input logic [511:0] chunk_pixels,
    input logic chunk_last, chunk_error,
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
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata,
    output logic scaled_valid,
    input logic scaled_ready,
    output logic [15:0] scaled_pixels,
    output logic scaled_last,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [HANDLE_BITS-1:0] done_handle
);
    logic writer_ready, writer_valid, writer_retire, writer_error;
    logic [32:0] writer_base;
    logic [HANDLE_BITS-1:0] writer_handle, reader_handle;
    logic reader_start, reader_ready, reader_valid, reader_error, reader_inflight;
    logic [8:0] reader_slot;
    logic aliasing, writer_failed;

    assign aliasing = reader_inflight && surface_slot == reader_slot;
    assign start_ready = writer_ready && !aliasing;
    assign reader_start = writer_valid && !writer_error;
    assign writer_failed = writer_valid && writer_error && !reader_inflight;
    assign writer_retire = writer_error ? writer_failed && done_ready : reader_ready;
    assign done_valid = reader_valid || writer_failed;
    assign done_error = reader_valid ? reader_error : writer_failed;
    assign done_handle = reader_valid ? reader_handle : writer_handle;

    avc_uhd_i420_store #(.HANDLE_BITS(HANDLE_BITS)) store (
        .clk, .reset, .start_valid(start_valid && !aliasing), .start_ready(writer_ready),
        .surface_base({surface_slot, 24'd0}), .surface_handle,
        .chunk_valid, .chunk_ready, .chunk_index, .chunk_pixels, .chunk_last, .chunk_error,
        .awvalid, .awready, .awaddr, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid,
        .done_valid(writer_valid), .done_ready(writer_retire), .done_error(writer_error),
        .done_base(writer_base), .done_handle(writer_handle)
    );
    avc_uhd_i420_scale #(.HANDLE_BITS(HANDLE_BITS)) scale (
        .clk, .reset, .start_valid(reader_start), .start_ready(reader_ready),
        .surface_base(writer_base), .surface_handle(writer_handle),
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
        .scaled_valid, .scaled_ready, .scaled_pixels, .scaled_last,
        .done_valid(reader_valid), .done_ready, .done_error(reader_error), .done_handle(reader_handle)
    );

    always_ff @(posedge clk) begin
        if (reset) reader_inflight <= 0;
        else if (reader_start && reader_ready) begin
            reader_slot <= writer_base[32:24];
            reader_inflight <= 1;
        end else if (reader_valid && done_ready) reader_inflight <= 0;
    end
endmodule
