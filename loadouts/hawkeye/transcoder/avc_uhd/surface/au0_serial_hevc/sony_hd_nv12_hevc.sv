// One committed tight NV12 frame into the exact P4 PCM reader and encoder.
module sony_hd_nv12_hevc (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [32:0] nv12_base,
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic sample_fire, sample_last,
    output logic [31:0] sample_data,
    output logic bytes_valid, bytes_last,
    input logic bytes_ready,
    output logic [31:0] bytes_data,
    output logic [2:0] bytes_count,
    output logic done_valid, done_error,
    input logic done_ready
);
    localparam logic [21:0] CODED_BYTES = 1920 * 1088 * 3 / 2;
    logic reader_ready, encoder_ready, reader_done, reader_seen, active, output_closed, fault;
    logic [7:0] reader_status;
    logic [21:0] reader_bytes, accepted_bytes;
    logic sample_valid, sample_ready, output_valid, output_last;
    wire launch = start_valid && start_ready;
    wire close_output = bytes_valid && bytes_ready && bytes_last;
    wire bad_report = reader_done && (reader_status != 0 || reader_bytes != CODED_BYTES);
    wire bad_sample = sample_fire && (accepted_bytes >= CODED_BYTES ||
                      sample_last != (accepted_bytes == CODED_BYTES - 22'd4));

    assign start_ready = !reset && !active && !done_valid && reader_ready && encoder_ready;
    assign sample_fire = active && sample_valid && sample_ready;
    assign bytes_valid = active && !fault && output_valid;
    assign bytes_last = bytes_valid && output_last;
    assign sample_ready = active && (fault || encoder_sample_ready);
    logic encoder_sample_ready;

    pcm_coding_unit_reader_avc4 #(.READ_WINDOW(8)) reader (
        .clk, .reset, .cmd_valid(launch), .cmd_ready(reader_ready),
        .luma_base(nv12_base), .chroma_base(nv12_base + 33'd2073600),
        .arvalid, .arready, .araddr, .rvalid, .rready, .rlast, .rresp, .rdata,
        .sample_valid, .sample_ready, .sample_data, .sample_last,
        .done_valid(reader_done), .done_ready(active), .done_bytes(reader_bytes), .done_status(reader_status)
    );

    hevc_pcm_encoder_pack4 #(.HEADER_FILE("codec-rtl/header.hex"), .PREFIX_FILE("codec-rtl/prefixes.hex")) encoder (
        .clk, .reset(reset || fault), .start_valid(launch), .start_ready(encoder_ready),
        .pixel_valid(active && !fault && sample_valid), .pixel_ready(encoder_sample_ready), .pixels(sample_data),
        .byte_valid(output_valid), .byte_ready(active && !fault && bytes_ready),
        .byte_data(bytes_data), .byte_count(bytes_count), .byte_last(output_last)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            done_valid <= 0;
            done_error <= 0;
            fault <= 0;
        end else begin
            if (done_valid && done_ready) begin
                done_valid <= 0;
                fault <= 0;
            end
            if (launch) begin
                active <= 1;
                accepted_bytes <= 0;
                reader_seen <= 0;
                output_closed <= 0;
                done_error <= 0;
            end else if (active) begin
                if (sample_fire) accepted_bytes <= accepted_bytes + 22'd4;
                if (reader_done) reader_seen <= 1;
                if (close_output) output_closed <= 1;
                if (bad_report || bad_sample) fault <= 1;
                if ((reader_seen || reader_done) && (fault || bad_report || bad_sample || output_closed || close_output)) begin
                    active <= 0;
                    done_valid <= 1;
                    done_error <= fault || bad_report || bad_sample || accepted_bytes != CODED_BYTES;
                end
            end
        end
    end
endmodule
