// Encode a fenced planar surface with ordered DDR output publication.
// The same datapath can ingest native 1440p or scale UHD I420 to 1440p.
module surface_av1_1440 #(
    parameter bit SCALE_UHD = 0,
    parameter bit NATIVE_UHD = 0,
    parameter int READ_WINDOW = 1,
    parameter int PIXEL_BYTES = 4
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [32:0] surface_base, output_base,
    output logic done_valid,
    input  logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] done_bytes,
    output logic recovery_required,
    output logic input_complete,
    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input  logic rvalid, rlast,
    output logic rready,
    input  logic [1:0] rresp,
    input  logic [6:0] rid,
    input  logic [255:0] rdata,
    output logic awvalid, wvalid, bready,
    input  logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic [1:0] bresp,
    input  logic [6:0] bid
);
    localparam int InputBytes = (SCALE_UHD || NATIVE_UHD) ? 12441600 : 5529600;
    localparam int InputWordBytes = SCALE_UHD ? 12 : PIXEL_BYTES;
    localparam logic [7:0] BAD_SURFACE = 8'he1;
    logic read_ready, write_ready, start;
    logic word_valid, word_ready, word_last, read_done, read_error;
    logic [8*InputWordBytes-1:0] surface_word;
    logic pixel_valid, pixel_ready;
    logic [8*PIXEL_BYTES-1:0] pixel;
    logic byte_valid, byte_ready, byte_last, encoder_error;
    logic [7:0] byte_data, source_status;
    logic source_done, scaler_error, fault, output_fault;

    initial begin
        if (SCALE_UHD && NATIVE_UHD)
            $error("Choose either 1440p scaling or native UHD output");
        if (!(PIXEL_BYTES inside {4, 8}))
            $error("The surface encoder accepts four or eight bytes per cycle");
    end

    assign start_ready = read_ready && write_ready && !recovery_required;
    assign start = start_valid && start_ready;
    assign fault = (read_done && read_error) || scaler_error || encoder_error;
    assign recovery_required = source_status != 0 || output_fault;

    if (READ_WINDOW == 1) begin : single_read
        linear_surface_stream #(.FRAME_BYTES(InputBytes), .WORD_BYTES(InputWordBytes)) source (
            .clk, .rst, .start_valid(start), .start_ready(read_ready), .surface_base,
            .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
            .word_valid, .word_ready, .word_last, .word(surface_word),
            .done_valid(read_done), .done_ready(1'b1), .done_error(read_error)
        );
    end else begin : read_ahead
        linear_surface_stream_ahead #(.FRAME_BYTES(InputBytes), .WORD_BYTES(InputWordBytes),
                                      .READ_WINDOW(READ_WINDOW)) source (
            .clk, .rst, .start_valid(start), .start_ready(read_ready), .surface_base,
            .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
            .word_valid, .word_ready, .word_last, .word(surface_word),
            .done_valid(read_done), .done_ready(1'b1), .done_error(read_error)
        );
    end
    if (SCALE_UHD) begin : scale
        logic wide_valid, wide_ready, wide_last;
        logic [63:0] wide_pixel;
        nv12_area_3to2 #(.PLANAR_I420(1)) scaler (
            .clk, .rst, .in_valid(word_valid), .in_last(word_last), .in_ready(word_ready),
            .in_data(surface_word), .out_valid(wide_valid), .out_ready(wide_ready),
            .out_data(wide_pixel), .out_uv(), .out_eol(), .out_last(wide_last), .error(scaler_error)
        );
        assign pixel_valid = wide_valid;
        assign input_complete = wide_valid && wide_ready && wide_last;
        if (PIXEL_BYTES == 8) begin : direct
            assign pixel = wide_pixel;
            assign wide_ready = pixel_ready;
        end else begin : split
            logic upper;
            assign pixel = upper ? wide_pixel[63:32] : wide_pixel[31:0];
            assign wide_ready = upper && pixel_ready;
            always_ff @(posedge clk)
                if (rst) upper <= 0;
                else if (pixel_valid && pixel_ready) upper <= !upper;
        end
    end else begin : bypass
        assign pixel_valid = word_valid;
        assign pixel = surface_word;
        assign word_ready = pixel_ready;
        assign scaler_error = 0;
        assign input_complete = word_valid && word_ready && word_last;
    end

    if (NATIVE_UHD) begin : uhd
        av1_dc_gop2160 #(.INPUT_BYTES(PIXEL_BYTES)) encoder (
            .clk, .rst(rst || recovery_required), .pixel_valid, .pixel_ready, .pixel,
            .byte_valid, .byte_ready, .byte_data, .byte_last, .error(encoder_error),
            .recon_sb(11'd0), .recon_y(), .recon_u(), .recon_v()
        );
    end else begin : qhd
        av1_dc_gop1440 #(.INPUT_BYTES(PIXEL_BYTES)) encoder (
            .clk, .rst(rst || recovery_required), .pixel_valid, .pixel_ready, .pixel,
            .byte_valid, .byte_ready, .byte_data, .byte_last, .error(encoder_error),
            .recon_sb(10'd0), .recon_y(), .recon_u(), .recon_v()
        );
    end
    prores_av1_egress_writer writer (
        .clk, .rst, .start_valid(start), .start_ready(write_ready), .output_base, .cancel(1'b0),
        .byte_valid, .byte_last, .byte_ready, .byte_data, .source_done, .source_status,
        .done_valid, .done_ready, .done_status, .done_bytes,
        .awvalid, .wvalid, .bready, .awready, .wready, .bvalid, .awaddr, .wdata, .wstrb, .bresp, .bid
    );

    always_ff @(posedge clk) begin
        if (rst) output_fault <= 0;
        else if (done_valid && done_status != 0) output_fault <= 1;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            source_done <= 0;
            source_status <= 0;
        end else if (start) begin
            source_done <= 0;
            source_status <= 0;
        end else if (fault || (byte_valid && byte_ready && byte_last)) begin
            source_done <= 1;
            if (fault) source_status <= BAD_SURFACE;
        end
    end
endmodule
