// One-reference Constrained Baseline. IDR uses PCM. P macroblocks use P_Skip
// when all reconstruction samples match the previous picture, and PCM otherwise.
// The caller owns distinct current and reference surfaces and rotates them only
// after accepting the byte stream and fencing all writes. The source is the exact
// reconstruction because the stream disables deblocking and uses no residual loss.
module avc_low_delay1080 (
    input  logic       clk,
    input  logic       reset,
    input  logic       start_valid,
    output logic       start_ready,
    input  logic       force_idr,
    output logic       reference_required,
    input  logic       pixel_valid,
    output logic       pixel_ready,
    input  logic [7:0] pixel_data,
    input  logic [7:0] reference_data,
    output logic       byte_valid,
    input  logic       byte_ready,
    output logic [7:0] byte_data,
    output logic       byte_last,
    input  logic       publish_valid,
    output logic       publish_ready,
    input  logic       publish_success
);
    `include "avc_intra_pcm_headers.svh"
    `include "avc_low_delay_fields.svh"

    localparam int Macroblocks = 120 * 68;
    localparam int IndexBits = $clog2(Macroblocks + 1);
    localparam int HeaderIndexBits = $clog2(HeaderBytes);
    typedef enum logic [3:0] {
        IDLE, HEADER, P_HEADER, LOAD_P, SKIP_CODE, PCM_TYPE, PCM_ALIGN,
        PCM, RBSP_STOP, RBSP_ALIGN, PUBLISH
    } state_t;
    state_t state;

    logic intra, idr_id, reference_valid;
    logic [3:0] picture_number;
    logic [HeaderIndexBits-1:0] header_index;
    logic [IndexBits-1:0] macroblock, skipped;
    logic [8:0] sample_index;
    logic [7:0] samples [384];
    logic all_match, match_last, final_block, skip_to_end;
    logic [24:0] codeword;
    logic [4:0] code_bits;
    logic [6:0] partial;
    logic [2:0] partial_bits;
    logic [1:0] zeros;
    logic [7:0] raw_byte;
    logic bit_source, bit_value, bit_consumed, raw_valid, escaped, raw_consumed, finish_pcm;

    function automatic logic [4:0] ue_length(input logic [IndexBits-1:0] value);
        logic [4:0] length;
        length = 1;
        for (int bit_index = 1; bit_index < IndexBits; bit_index++) begin
            if (value[bit_index]) length = 5'(2 * bit_index + 1);
        end
        return length;
    endfunction

    assign start_ready = !reset && state == IDLE;
    assign reference_required = !reset && (state == IDLE ? reference_valid && !force_idr : !intra);
    assign publish_ready = !reset && state == PUBLISH;
    assign pixel_ready = !reset && (state == LOAD_P || (state == PCM && intra && byte_ready && !escaped));
    assign final_block = macroblock == IndexBits'(Macroblocks - 1);
    assign match_last = all_match && pixel_data == reference_data;
    assign finish_pcm = state == PCM && raw_consumed && sample_index == 9'd383;
    assign bit_source = state == P_HEADER || state == SKIP_CODE || state == PCM_TYPE ||
                        state == PCM_ALIGN || state == RBSP_STOP || state == RBSP_ALIGN;
    always_comb begin
        case (state)
            P_HEADER, SKIP_CODE, PCM_TYPE: bit_value = codeword[code_bits - 1'b1];
            RBSP_STOP: bit_value = 1'b1;
            default: bit_value = 1'b0;
        endcase
    end
    assign raw_valid = state == HEADER || (state == PCM && (!intra || pixel_valid)) ||
                       (bit_source && partial_bits == 3'd7);
    always_comb begin
        case (state)
            HEADER: raw_byte = intra ? (idr_id ? Header1[header_index] : Header0[header_index]) :
                               PredictedPrefix[header_index[3:0]];
            PCM: raw_byte = intra ? pixel_data : samples[sample_index];
            default: raw_byte = {partial, bit_value};
        endcase
    end
    assign escaped = state != HEADER && zeros == 2 && raw_byte < 4;
    assign byte_data = escaped ? 8'h03 : raw_byte;
    assign byte_valid = !reset && raw_valid;
    assign byte_last = byte_valid && !escaped && (state == RBSP_STOP || state == RBSP_ALIGN);
    assign raw_consumed = byte_valid && byte_ready && !escaped;
    assign bit_consumed = bit_source && (!raw_valid || raw_consumed);

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            reference_valid <= 0;
            picture_number <= 0;
            idr_id <= 0;
        end else begin
            if (byte_valid && byte_ready) begin
                if (byte_data != 0) zeros <= 0;
                else if (zeros != 2) zeros <= zeros + 1'b1;
            end
            if (bit_consumed) begin
                partial <= {partial[5:0], bit_value};
                partial_bits <= partial_bits + 1'b1;
                if (partial_bits == 3'd7) partial <= 0;
            end
            case (state)
                IDLE: if (start_valid) begin
                    state <= HEADER;
                    intra <= !reference_required;
                    header_index <= 0;
                    macroblock <= 0;
                    sample_index <= 0;
                    all_match <= 1;
                    skipped <= 0;
                    zeros <= 0;
                    partial <= 0;
                    partial_bits <= 0;
                end
                HEADER: if (raw_consumed) begin
                    header_index <= header_index + 1'b1;
                    if (intra && header_index == HeaderIndexBits'(HeaderBytes - 1)) state <= PCM;
                    if (!intra && header_index == HeaderIndexBits'(11 - 1)) begin
                        codeword <= {7'b0, predicted_slice_header(picture_number)};
                        code_bits <= 5'd18;
                        state <= P_HEADER;
                    end
                end
                P_HEADER: if (bit_consumed) begin
                    code_bits <= code_bits - 1'b1;
                    if (code_bits == 1) state <= LOAD_P;
                end
                LOAD_P: if (pixel_valid) begin
                    samples[sample_index] <= pixel_data;
                    all_match <= match_last;
                    sample_index <= sample_index + 1'b1;
                    if (sample_index == 9'd383) begin
                        sample_index <= 0;
                        all_match <= 1;
                        if (match_last && !final_block) begin
                            skipped <= skipped + 1'b1;
                            macroblock <= macroblock + 1'b1;
                        end else begin
                            skip_to_end <= match_last;
                            // ue(skip count): store count+1 with leading zero padding.
                            codeword <= 25'(skipped) + (match_last ? 25'd2 : 25'd1);
                            code_bits <= ue_length(skipped + (match_last ? IndexBits'(2) : IndexBits'(1)));
                            state <= SKIP_CODE;
                        end
                    end
                end
                SKIP_CODE: if (bit_consumed) begin
                    code_bits <= code_bits - 1'b1;
                    if (code_bits == 1) begin
                        state <= skip_to_end ? RBSP_STOP : PCM_TYPE;
                        codeword <= 25'd31;  // P slice I_PCM ue(30).
                        code_bits <= 5'd9;
                    end
                end
                PCM_TYPE: if (bit_consumed) begin
                    code_bits <= code_bits - 1'b1;
                    if (code_bits == 1) state <= partial_bits == 3'd7 ? PCM : PCM_ALIGN;
                end
                PCM_ALIGN: if (raw_consumed) state <= PCM;
                PCM: if (raw_consumed) sample_index <= sample_index + 1'b1;
                RBSP_STOP: if (bit_consumed && !raw_consumed) state <= RBSP_ALIGN;
                RBSP_ALIGN: ;
                PUBLISH: if (publish_valid) begin
                    state <= IDLE;
                    reference_valid <= publish_success;
                    if (publish_success) begin
                        picture_number <= intra ? 4'd1 : picture_number + 1'b1;
                        if (intra) idr_id <= !idr_id;
                    end
                end
                default: state <= IDLE;
            endcase
            if (finish_pcm) begin
                sample_index <= 0;
                skipped <= 0;
                if (final_block) state <= RBSP_STOP;
                else begin
                    macroblock <= macroblock + 1'b1;
                    state <= intra ? PCM_TYPE : LOAD_P;
                    codeword <= 25'd26;  // I slice I_PCM ue(25).
                    code_bits <= 5'd9;
                end
            end
            if (byte_last && byte_ready) state <= PUBLISH;
        end
    end
endmodule
