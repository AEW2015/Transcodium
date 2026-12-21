// Scale leased UHD I420 into private memory, fence it, then encode its coding units.
module surface_pcm_1440 #(
    parameter bit HEVC = 1,
    parameter int HEADER_BYTES = 96,
    parameter string HEADER_FILE = "header.hex",
    parameter string PREFIX_FILE = "prefixes.hex"
) (
    input logic clk, rst, start_valid,
    output logic start_ready,
    input logic [32:0] surface_base, scaled_base, output_base,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [23:0] done_bytes,
    output logic recovery_required, scale_complete, sample_complete,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata,
    output logic awvalid, wvalid, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid
);
    localparam int RAW_BYTES = 12441600;
    localparam int WIDTH = 2560, HEIGHT = 1440;
    localparam int LUMA_BYTES = WIDTH * HEIGHT;
    localparam int SCALED_BYTES = LUMA_BYTES * 3 / 2;
    localparam int FRAME_UNITS = (WIDTH / 16) * (HEIGHT / 16);
    localparam logic [7:0] BAD_READ = 8'he1;
    typedef enum logic [2:0] {IDLE, SCALE, START_PCM, PCM, REPORT, HALTED} phase_t;
    phase_t phase;

    logic raw_ready, raw_valid, raw_last, raw_word_ready, raw_done, raw_error;
    logic [95:0] raw_word;
    logic scale_ready, scale_valid, scale_last, scale_data_ready, scale_error;
    logic [63:0] scale_word;
    logic scale_start, scale_writer_ready, scaled_report, scaled_source_done, scale_read_finished, scale_last_seen;
    logic [7:0] scaled_status, scale_source_status;
    logic [23:0] scaled_length;
    logic pcm_start, pcm_reader_ready, pcm_encoder_ready, pcm_writer_ready;
    logic sample_valid, sample_ready, sample_last, sample_done, encode_input_fault;
    logic [1:0] sample_status;
    logic byte_valid, byte_ready, byte_last, pcm_source_done, pcm_writer_done;
    logic [7:0] sample_data, byte_data, pcm_status;
    logic [23:0] pcm_length;
    logic scale_arvalid, scale_rready, pcm_arvalid, pcm_rready;
    logic [32:0] scale_araddr;
    logic [63:0] pcm_araddr;
    logic [7:0] scale_arlen;
    logic scale_awvalid, scale_wvalid, scale_bready, pcm_awvalid, pcm_wvalid, pcm_bready;
    logic [32:0] scale_awaddr, pcm_awaddr;
    logic [255:0] scale_wdata, pcm_wdata;
    logic [31:0] scale_wstrb, pcm_wstrb;

    assign start_ready = phase == IDLE && raw_ready && scale_writer_ready;
    assign scale_start = start_valid && start_ready;
    assign pcm_start = phase == START_PCM && pcm_reader_ready && pcm_encoder_ready && pcm_writer_ready;
    assign done_valid = phase == REPORT;
    assign recovery_required = phase == HALTED || (done_valid && done_status != 0);
    assign scaled_source_done = scale_read_finished && (scale_last_seen || scale_source_status != 0);
    assign raw_word_ready = scale_ready || scale_error;
    assign scale_complete = phase == SCALE && scaled_report && scaled_status == 0;
    assign sample_complete = phase == PCM && sample_valid && sample_ready && sample_last;
    assign arvalid = phase == SCALE ? scale_arvalid : phase == PCM && pcm_arvalid;
    assign araddr = phase == SCALE ? scale_araddr : pcm_araddr[32:0];
    assign arlen = phase == SCALE ? scale_arlen : 8'd0;
    assign rready = phase == SCALE ? scale_rready : phase == PCM && pcm_rready;
    assign awvalid = phase == SCALE ? scale_awvalid : phase == PCM && pcm_awvalid;
    assign wvalid = phase == SCALE ? scale_wvalid : phase == PCM && pcm_wvalid;
    assign bready = phase == SCALE ? scale_bready : phase == PCM && pcm_bready;
    assign awaddr = phase == SCALE ? scale_awaddr : pcm_awaddr;
    assign wdata = phase == SCALE ? scale_wdata : pcm_wdata;
    assign wstrb = phase == SCALE ? scale_wstrb : pcm_wstrb;

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            done_status <= 0;
            done_bytes <= 0;
            scale_read_finished <= 0;
            scale_last_seen <= 0;
            scale_source_status <= 0;
            encode_input_fault <= 0;
            pcm_source_done <= 0;
        end else case (phase)
            IDLE: if (scale_start) begin
                phase <= SCALE;
                scale_read_finished <= 0;
                scale_last_seen <= 0;
                scale_source_status <= 0;
                done_bytes <= 0;
                done_status <= 0;
            end
            SCALE: begin
                if (raw_done) scale_read_finished <= 1;
                if (scale_error || (raw_done && raw_error)) scale_source_status <= BAD_READ;
                if (scale_valid && scale_data_ready && scale_last) scale_last_seen <= 1;
                if (scaled_report) begin
                    if (scaled_status == 0 && scaled_length == 24'(SCALED_BYTES)) phase <= START_PCM;
                    else begin
                        done_status <= scaled_status != 0 ? scaled_status : BAD_READ;
                        phase <= REPORT;
                    end
                end
            end
            START_PCM: if (pcm_start) begin
                encode_input_fault <= 0;
                pcm_source_done <= 0;
                phase <= PCM;
            end
            PCM: begin
                if (sample_done && sample_status != 0) begin
                    encode_input_fault <= 1;
                    pcm_source_done <= 1;
                end else if (byte_valid && byte_ready && byte_last) begin
                    pcm_source_done <= 1;
                end
                if (pcm_writer_done) begin
                    done_status <= pcm_status;
                    done_bytes <= pcm_length;
                    phase <= REPORT;
                end
            end
            REPORT: if (done_ready) phase <= done_status == 0 ? IDLE : HALTED;
            default: ;
        endcase
    end

    linear_surface_stream_ahead #(.FRAME_BYTES(RAW_BYTES), .WORD_BYTES(12), .READ_WINDOW(4)) raw_reader (
        .clk, .rst, .start_valid(scale_start), .start_ready(raw_ready), .surface_base,
        .arvalid(scale_arvalid), .arready(arready && phase == SCALE), .araddr(scale_araddr), .arlen(scale_arlen),
        .rvalid(rvalid && phase == SCALE), .rlast, .rready(scale_rready), .rresp, .rid, .rdata,
        .word_valid(raw_valid), .word_ready(raw_word_ready), .word_last(raw_last), .word(raw_word),
        .done_valid(raw_done), .done_ready(1'b1), .done_error(raw_error)
    );
    nv12_area_3to2 #(.PLANAR_I420(1)) scaler (
        .clk, .rst, .in_valid(raw_valid && !scale_error), .in_last(raw_last), .in_ready(scale_ready), .in_data(raw_word),
        .out_valid(scale_valid), .out_ready(scale_data_ready), .out_data(scale_word), .out_uv(), .out_eol(),
        .out_last(scale_last), .error(scale_error)
    );
    geometry_egress_writer #(.WORD_BYTES(8), .CAPACITY(SCALED_BYTES)) scaled_writer (
        .clk, .rst, .start_valid(scale_start), .start_ready(scale_writer_ready), .output_base(scaled_base),
        .cancel(1'b0), .byte_valid(scale_valid), .byte_last(scale_last), .byte_ready(scale_data_ready), .byte_data(scale_word),
        .source_done(scaled_source_done), .source_status(scale_source_status),
        .done_valid(scaled_report), .done_ready(phase == SCALE), .done_status(scaled_status), .done_bytes(scaled_length),
        .awvalid(scale_awvalid), .wvalid(scale_wvalid), .bready(scale_bready),
        .awready(awready && phase == SCALE), .wready(wready && phase == SCALE), .bvalid(bvalid && phase == SCALE),
        .awaddr(scale_awaddr), .wdata(scale_wdata), .wstrb(scale_wstrb), .bresp, .bid
    );
    nv12_coding_unit_reader #(.LUMA_PITCH(WIDTH), .CHROMA_PITCH(WIDTH/2), .WIDTH(WIDTH), .HEIGHT(HEIGHT),
                              .PLANAR_I420(1)) coding_units (
        .clk, .reset(rst), .cmd_valid(pcm_start), .cmd_ready(pcm_reader_ready),
        .luma_base(64'(scaled_base)), .chroma_base(64'(scaled_base) + 64'(LUMA_BYTES)),
        .arvalid(pcm_arvalid), .arready(arready && phase == PCM), .araddr(pcm_araddr),
        .rvalid(rvalid && phase == PCM), .rready(pcm_rready), .rlast, .rresp, .rdata,
        .sample_valid, .sample_ready, .sample_data, .sample_last,
        .done_valid(sample_done), .done_ready(1'b1), .done_status(sample_status)
    );
    pcm_picture_encoder #(.HEVC(HEVC), .HEVC_HEADER_BYTES(HEADER_BYTES), .HEVC_HEADER(HEADER_FILE),
                          .HEVC_PREFIX(PREFIX_FILE), .FRAME_UNITS(FRAME_UNITS)) encoder (
        .clk, .reset(rst || encode_input_fault), .start_valid(pcm_start), .start_ready(pcm_encoder_ready),
        .sample_valid, .sample_ready, .sample_data, .byte_valid, .byte_ready, .byte_data, .byte_last
    );
    geometry_egress_writer #(.WORD_BYTES(1), .CAPACITY(8 * 1024 * 1024)) output_writer (
        .clk, .rst, .start_valid(pcm_start), .start_ready(pcm_writer_ready), .output_base,
        .cancel(1'b0), .byte_valid, .byte_last, .byte_ready, .byte_data,
        .source_done(pcm_source_done), .source_status(encode_input_fault ? BAD_READ : 8'd0),
        .done_valid(pcm_writer_done), .done_ready(phase == PCM), .done_status(pcm_status), .done_bytes(pcm_length),
        .awvalid(pcm_awvalid), .wvalid(pcm_wvalid), .bready(pcm_bready),
        .awready(awready && phase == PCM), .wready(wready && phase == PCM), .bvalid(bvalid && phase == PCM),
        .awaddr(pcm_awaddr), .wdata(pcm_wdata), .wstrb(pcm_wstrb), .bresp, .bid
    );
endmodule
