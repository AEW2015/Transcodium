// Encode an already B-fenced native 1440p I420 surface. The enclosing
// transaction retains the decoder's surface until the encoded fence retires.
module pcm_i420_1440 #(
    parameter bit HEVC = 1,
    parameter int HEADER_BYTES = 96,
    parameter string HEADER_FILE = "header.hex",
    parameter string PREFIX_FILE = "prefixes.hex"
) (
    input logic clk, rst, start_valid,
    output logic start_ready,
    input logic [32:0] surface_base, output_base,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [23:0] done_bytes,
    output logic recovery_required, sample_complete,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    input logic [255:0] rdata
);
    localparam int WIDTH = 2560, HEIGHT = 1440;
    localparam int LUMA_BYTES = WIDTH * HEIGHT;
    localparam int FRAME_UNITS = (WIDTH / 16) * (HEIGHT / 16);
    localparam logic [7:0] BAD_READ = 8'he1;
    logic start, reader_ready, encoder_ready, writer_ready;
    logic sample_valid, sample_ready, sample_last, sample_done, input_fault;
    logic [1:0] sample_status;
    logic byte_valid, byte_ready, byte_last, packet_done, output_fault;
    logic [7:0] sample_data, byte_data;
    logic [63:0] plane_araddr;

    assign start_ready = reader_ready && encoder_ready && writer_ready && !recovery_required;
    assign start = start_valid && start_ready;
    assign recovery_required = input_fault || output_fault || (done_valid && done_status != 0);
    assign araddr = plane_araddr[32:0];
    assign arlen = 0;
    assign sample_complete = sample_valid && sample_ready && sample_last;

    always_ff @(posedge clk) begin
        if (rst) begin
            input_fault <= 0;
            output_fault <= 0;
            packet_done <= 0;
        end else begin
            if (start) packet_done <= 0;
            if (sample_done && sample_status != 0) begin
                input_fault <= 1;
                packet_done <= 1;
            end else if (byte_valid && byte_ready && byte_last) begin
                packet_done <= 1;
            end
            if (done_valid && done_status != 0) output_fault <= 1;
        end
    end

    nv12_coding_unit_reader #(.LUMA_PITCH(WIDTH), .CHROMA_PITCH(WIDTH/2), .WIDTH(WIDTH),
                              .HEIGHT(HEIGHT), .PLANAR_I420(1)) coding_units (
        .clk, .reset(rst), .cmd_valid(start), .cmd_ready(reader_ready),
        .luma_base(64'(surface_base)), .chroma_base(64'(surface_base) + 64'(LUMA_BYTES)),
        .arvalid, .arready, .araddr(plane_araddr), .rvalid, .rready, .rlast, .rresp, .rdata,
        .sample_valid, .sample_ready, .sample_data, .sample_last,
        .done_valid(sample_done), .done_ready(1'b1), .done_status(sample_status)
    );
    pcm_picture_encoder #(.HEVC(HEVC), .HEVC_HEADER_BYTES(HEADER_BYTES), .HEVC_HEADER(HEADER_FILE),
                          .HEVC_PREFIX(PREFIX_FILE), .FRAME_UNITS(FRAME_UNITS)) encoder (
        .clk, .reset(rst || input_fault), .start_valid(start), .start_ready(encoder_ready),
        .sample_valid, .sample_ready, .sample_data, .byte_valid, .byte_ready, .byte_data, .byte_last
    );
    geometry_egress_writer #(.WORD_BYTES(1), .CAPACITY(8 * 1024 * 1024)) writer (
        .clk, .rst, .start_valid(start), .start_ready(writer_ready), .output_base, .cancel(1'b0),
        .byte_valid, .byte_last, .byte_ready, .byte_data,
        .source_done(packet_done), .source_status(input_fault ? BAD_READ : 8'd0),
        .done_valid, .done_ready, .done_status, .done_bytes,
        .awvalid, .wvalid, .bready, .awready, .wready, .bvalid, .awaddr, .wdata, .wstrb, .bresp, .bid
    );
endmodule
