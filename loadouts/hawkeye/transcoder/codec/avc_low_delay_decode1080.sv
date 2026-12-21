// Fixed 1080p Baseline I_PCM/P_Skip decoder. Compressed framing selects a
// single IDR or P NAL; the decoder independently checks the exact header.
// All pixels are provisional until a successful decode and external write fence.
module avc_low_delay_decode1080 (
    input  logic        clk,
    input  logic        reset,
    input  logic        start_valid,
    output logic        start_ready,
    input  logic        predicted,
    input  logic        byte_valid,
    output logic        byte_ready,
    input  logic [7:0]  byte_data,
    input  logic        byte_last,
    input  logic        reference_valid,
    output logic        reference_ready,
    input  logic [7:0]  reference_data,
    output logic        pixel_valid,
    input  logic        pixel_ready,
    output logic [7:0]  pixel_data,
    output logic [21:0] pixel_index,
    output logic        done_valid,
    input  logic        done_ready,
    output logic [7:0]  done_status,
    input  logic        publish_valid,
    output logic        publish_ready,
    input  logic        publish_success
);
    `include "avc_low_delay_fields.svh"

    localparam int Macroblocks = 120 * 68;
    localparam int IndexBits = $clog2(Macroblocks + 1);
    localparam logic [7:0] OK = 8'h00, UNSUPPORTED_HEADER = 8'h20, UNSUPPORTED_MB = 8'h21,
                           BAD_RBSP = 8'h22, TRUNCATED = 8'h23, TRAILING_DATA = 8'h24,
                           NO_REFERENCE = 8'h25, BAD_SKIP = 8'h26;
    localparam logic [8:0] PcmCode = 9'd31;
    typedef enum logic [3:0] {
        IDLE, INTRA, P_PREFIX, P_HEADER, SKIP_CODE, SKIP_SAMPLES, PCM_TYPE, PCM_ALIGN,
        PCM, TRAILER, DRAIN, REPORT, PUBLISH
    } state_t;
    state_t state;

    logic intra_byte_ready, intra_pixel_valid, intra_status_valid;
    logic [7:0] intra_pixel, intra_status;
    logic has_reference, intra_picture;
    logic [3:0] picture_number, prefix_index;
    logic [17:0] expected_header;
    logic [4:0] header_left;
    logic [8:0] sample_index;
    logic [IndexBits-1:0] macroblock, skipped_left;
    logic [1:0] zeros;
    logic escape, pending_escape, malformed_raw, consumed, raw_payload;
    logic bit_state, input_finished, bit_present, bit_value;
    logic [7:0] bit_buffer;
    logic [3:0] bits_left, leading, suffix_left, pcm_code_left;
    logic [IndexBits-1:0] skip_accumulator, skip_value;
    logic prefix_seen, skip_complete, stop_seen;

    avc_intra_pcm_decode1080 intra_decoder (
        .clk, .reset, .start_valid(start_valid && start_ready && !predicted), .start_ready(),
        .byte_valid(byte_valid && state == INTRA), .byte_ready(intra_byte_ready), .byte_data, .byte_last,
        .pixel_valid(intra_pixel_valid), .pixel_ready(pixel_ready && state == INTRA), .pixel_data(intra_pixel),
        .done_valid(intra_status_valid), .done_ready(state == INTRA), .done_status(intra_status)
    );

    assign start_ready = !reset && state == IDLE;
    assign done_valid = !reset && state == REPORT;
    assign publish_ready = !reset && state == PUBLISH;
    assign expected_header = predicted_slice_header(picture_number);
    assign bit_state = state == P_HEADER || state == SKIP_CODE || state == PCM_TYPE ||
                       state == PCM_ALIGN || state == TRAILER;
    assign bit_present = bit_state && bits_left != 0;
    assign bit_value = bit_buffer[7];
    assign escape = zeros == 2 && byte_data == 3;
    assign malformed_raw = (zeros == 2 && byte_data < 3) || (pending_escape && byte_data > 3);
    assign raw_payload = !escape && !malformed_raw;
    assign byte_ready = !reset && (state == INTRA ? intra_byte_ready :
                        state == P_PREFIX || state == DRAIN ||
                        (bit_state && bits_left == 0 && !input_finished) ||
                        (state == PCM && !input_finished && (!raw_payload || byte_last || pixel_ready)));
    assign consumed = byte_valid && byte_ready;
    assign pixel_valid = !reset && (state == INTRA ? intra_pixel_valid :
                         state == SKIP_SAMPLES ? reference_valid :
                         state == PCM && byte_valid && raw_payload && !byte_last && !input_finished);
    assign pixel_data = state == INTRA ? intra_pixel : state == SKIP_SAMPLES ? reference_data : byte_data;
    assign reference_ready = !reset && state == SKIP_SAMPLES && pixel_ready;
    assign skip_complete = (!prefix_seen && bit_value && leading == 0) || (prefix_seen && suffix_left == 1);
    assign skip_value = prefix_seen ? {skip_accumulator[IndexBits-2:0], bit_value} - 1'b1 : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            done_status <= OK;
            has_reference <= 0;
            picture_number <= 0;
        end else begin
            if (pixel_valid && pixel_ready) pixel_index <= pixel_index + 1'b1;
            if (bit_present) begin
                bits_left <= bits_left - 1'b1;
                bit_buffer <= {bit_buffer[6:0], 1'b0};
            end
            if (consumed && (bit_state || state == PCM)) begin
                if (byte_data != 0) zeros <= 0;
                else if (zeros != 2) zeros <= zeros + 1'b1;
                pending_escape <= escape;
                input_finished <= byte_last;
                if (malformed_raw || (escape && byte_last)) begin
                    done_status <= BAD_RBSP;
                    state <= byte_last ? REPORT : DRAIN;
                end else if (bit_state && raw_payload) begin
                    bit_buffer <= byte_data;
                    bits_left <= 4'd8;
                end
            end
            case (state)
                IDLE: if (start_valid) begin
                    intra_picture <= !predicted;
                    done_status <= OK;
                    pixel_index <= 0;
                    sample_index <= 0;
                    macroblock <= 0;
                    prefix_index <= 0;
                    header_left <= 5'd18;
                    bits_left <= 0;
                    leading <= 0;
                    prefix_seen <= 0;
                    pending_escape <= 0;
                    input_finished <= 0;
                    zeros <= 0;
                    if (!predicted) state <= INTRA;
                    else if (has_reference) state <= P_PREFIX;
                    else begin
                        done_status <= NO_REFERENCE;
                        state <= DRAIN;
                    end
                end
                INTRA: if (intra_status_valid) begin
                    done_status <= intra_status;
                    state <= REPORT;
                end
                P_PREFIX: if (consumed) begin
                    if (byte_data != PredictedPrefix[prefix_index] || byte_last) begin
                        done_status <= byte_last ? TRUNCATED : UNSUPPORTED_HEADER;
                        state <= byte_last ? REPORT : DRAIN;
                    end else if (prefix_index == 4'd10) state <= P_HEADER;
                    else prefix_index <= prefix_index + 1'b1;
                end
                P_HEADER: if (bit_present) begin
                    header_left <= header_left - 1'b1;
                    if (bit_value != expected_header[header_left - 1'b1]) begin
                        done_status <= UNSUPPORTED_HEADER;
                        state <= input_finished ? REPORT : DRAIN;
                    end else if (header_left == 1) state <= SKIP_CODE;
                end
                SKIP_CODE: if (bit_present) begin
                    if (skip_complete) begin
                        leading <= 0;
                        prefix_seen <= 0;
                        if (skip_value > IndexBits'(Macroblocks) - macroblock) begin
                            done_status <= BAD_SKIP;
                            state <= input_finished ? REPORT : DRAIN;
                        end else if (skip_value != 0) begin
                            skipped_left <= skip_value;
                            state <= SKIP_SAMPLES;
                        end else begin
                            pcm_code_left <= 4'd9;
                            state <= PCM_TYPE;
                        end
                    end else if (prefix_seen) begin
                        suffix_left <= suffix_left - 1'b1;
                        skip_accumulator <= {skip_accumulator[IndexBits-2:0], bit_value};
                    end else if (bit_value) begin
                        suffix_left <= leading;
                        skip_accumulator <= 1;
                        prefix_seen <= 1;
                    end else if (leading < 4'(IndexBits - 1)) leading <= leading + 1'b1;
                    else begin
                        done_status <= BAD_SKIP;
                        state <= input_finished ? REPORT : DRAIN;
                    end
                end
                SKIP_SAMPLES: if (pixel_valid && pixel_ready) begin
                    sample_index <= sample_index + 1'b1;
                    if (sample_index == 9'd383) begin
                        sample_index <= 0;
                        macroblock <= macroblock + 1'b1;
                        skipped_left <= skipped_left - 1'b1;
                        if (macroblock == IndexBits'(Macroblocks - 1)) begin
                            stop_seen <= 0;
                            state <= TRAILER;
                        end else if (skipped_left == 1) begin
                            pcm_code_left <= 4'd9;
                            state <= PCM_TYPE;
                        end
                    end
                end
                PCM_TYPE: if (bit_present) begin
                    pcm_code_left <= pcm_code_left - 1'b1;
                    if (bit_value != PcmCode[pcm_code_left - 1'b1]) begin
                        done_status <= UNSUPPORTED_MB;
                        state <= input_finished ? REPORT : DRAIN;
                    end else if (pcm_code_left == 1) state <= bits_left == 1 ? PCM : PCM_ALIGN;
                end
                PCM_ALIGN: if (bit_present) begin
                    if (bit_value) begin
                        done_status <= BAD_RBSP;
                        state <= input_finished ? REPORT : DRAIN;
                    end else if (bits_left == 1) state <= PCM;
                end
                PCM: if (consumed && raw_payload && !byte_last) begin
                    sample_index <= sample_index + 1'b1;
                    if (sample_index == 9'd383) begin
                        sample_index <= 0;
                        macroblock <= macroblock + 1'b1;
                        if (macroblock == IndexBits'(Macroblocks - 1)) begin
                            stop_seen <= 0;
                            state <= TRAILER;
                        end else state <= SKIP_CODE;
                    end
                end
                TRAILER: if (bit_present) begin
                    stop_seen <= 1;
                    if (bit_value == stop_seen) begin
                        done_status <= BAD_RBSP;
                        state <= input_finished ? REPORT : DRAIN;
                    end else if (bits_left == 1) begin
                        done_status <= input_finished ? OK : TRAILING_DATA;
                        state <= input_finished ? REPORT : DRAIN;
                    end
                end
                DRAIN: if (consumed && byte_last) state <= REPORT;
                REPORT: if (done_ready) begin
                    if (done_status == OK) state <= PUBLISH;
                    else state <= IDLE;
                end
                PUBLISH: if (publish_valid) begin
                    state <= IDLE;
                    has_reference <= publish_success;
                    if (publish_success) picture_number <= intra_picture ? 4'd1 : picture_number + 1'b1;
                end
                default: state <= IDLE;
            endcase
            if ((bit_state && bits_left == 0 && input_finished) ||
                (state == PCM && (input_finished || (consumed && raw_payload && byte_last)))) begin
                done_status <= TRUNCATED;
                state <= REPORT;
            end
        end
    end
endmodule
