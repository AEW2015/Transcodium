`timescale 1ns/1ps

// Diagnostic subset: one Annex B, I_PCM-only IDR slice per 1920x1080 picture.
// The sample stream is 256 Y, 64 Cb and 64 Cr bytes per coded macroblock.
package avc_pcm_profile;
    localparam int BLOCK_COUNT = 120 * 68;
    localparam logic [215:0] PREFIX = 216'h0000000167420034dc0780227e540000000168ce3c800000000165;
    localparam logic [31:0] FIRST_MARKER_EVEN = 32'hb84a0d00;
    localparam logic [31:0] FIRST_MARKER_ODD = 32'hb8228340;

    function automatic logic [7:0] prefix_byte(input logic [4:0] index);
        return PREFIX[(26 - int'(index)) * 8 +: 8];
    endfunction

    function automatic logic [7:0] first_byte(input logic odd, input logic [1:0] index);
        logic [31:0] bytes;
        bytes = odd ? FIRST_MARKER_ODD : FIRST_MARKER_EVEN;
        return bytes[(3 - int'(index)) * 8 +: 8];
    endfunction
endpackage

module avc_pcm_encode #(
    parameter int MACROBLOCKS = avc_pcm_profile::BLOCK_COUNT,
    parameter int PREFIX_BYTES = 27,
    parameter logic [8*PREFIX_BYTES-1:0] NAL_PREFIX = avc_pcm_profile::PREFIX,
    localparam int BI = MACROBLOCKS > 1 ? $clog2(MACROBLOCKS) : 1,
    localparam int HI = PREFIX_BYTES > 1 ? $clog2(PREFIX_BYTES) : 1
) (
    input logic clk, reset,
    input logic in_valid,
    input logic [7:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last,
    output logic [7:0] out_data
);
    import avc_pcm_profile::*;
    typedef enum logic [2:0] {IDLE, HEAD, FIRST, NEXT, SAMPLES, TAIL} state_t;
    state_t state;
    logic odd;
    logic [HI-1:0] header_index;
    logic [1:0] marker_index, zeros;
    logic [8:0] sample_index;
    logic [BI-1:0] block_index;
    logic [7:0] rbsp_data;
    logic escape_byte;

    always_comb begin
        out_valid = state != IDLE && (state != SAMPLES || in_valid);
        case (state)
            HEAD: rbsp_data = NAL_PREFIX[(PREFIX_BYTES - 1 - int'(header_index)) * 8 +: 8];
            FIRST: rbsp_data = first_byte(odd, marker_index);
            NEXT: rbsp_data = marker_index == 0 ? 8'h0d : 8'h00;
            SAMPLES: rbsp_data = in_data;
            default: rbsp_data = 8'h80;
        endcase
        escape_byte = state != HEAD && zeros == 2 && rbsp_data < 4;
        out_data = escape_byte ? 8'h03 : rbsp_data;
        in_ready = state == SAMPLES && out_ready && !escape_byte;
        out_last = state == TAIL;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            odd <= 0;
            header_index <= 0;
            marker_index <= 0;
            zeros <= 0;
            sample_index <= 0;
            block_index <= 0;
        end else if (state == IDLE) begin
            if (in_valid) state <= HEAD;
        end else if (out_valid && out_ready) begin
            if (escape_byte) begin
                zeros <= 0;
            end else begin
                zeros <= state != HEAD && rbsp_data == 0 ? zeros + 1'b1 : 2'd0;
                case (state)
                    HEAD: if (header_index == HI'(PREFIX_BYTES-1)) begin
                        header_index <= 0;
                        state <= FIRST;
                    end else header_index <= header_index + 1'b1;
                    FIRST, NEXT: if (marker_index == (state == FIRST ? 2'd3 : 2'd1)) begin
                        marker_index <= 0;
                        state <= SAMPLES;
                    end else marker_index <= marker_index + 1'b1;
                    SAMPLES: if (sample_index == 383) begin
                        sample_index <= 0;
                        if (block_index == BI'(MACROBLOCKS - 1)) begin
                            block_index <= 0;
                            state <= TAIL;
                        end else begin
                            block_index <= block_index + 1'b1;
                            state <= NEXT;
                        end
                    end else sample_index <= sample_index + 1'b1;
                    TAIL: begin
                        odd <= !odd;
                        state <= IDLE;
                    end
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule

module avc_pcm_decode (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, picture_done, error,
    output logic [7:0] out_data
);
    import avc_pcm_profile::*;
    typedef enum logic [2:0] {HEAD, FIRST, NEXT, SAMPLES, TAIL} state_t;
    state_t state;
    logic odd, after_escape;
    logic [4:0] header_index;
    logic [1:0] marker_index, zeros;
    logic [8:0] sample_index;
    logic [12:0] block_index;
    logic escape_byte, invalid_escape;
    logic [7:0] expected;

    always_comb begin
        escape_byte = state != HEAD && zeros == 2 && in_data == 8'h03;
        invalid_escape = state != HEAD &&
            ((after_escape && in_data > 3) || (zeros == 2 && in_data < 3));
        in_ready = !error && (state != SAMPLES || escape_byte || out_ready);
        out_valid = !error && in_valid && state == SAMPLES && !escape_byte && !invalid_escape && !in_last;
        out_data = in_data;
        case (state)
            HEAD: expected = prefix_byte(header_index);
            FIRST: expected = first_byte(odd, marker_index);
            NEXT: expected = marker_index == 0 ? 8'h0d : 8'h00;
            default: expected = 8'h80;
        endcase
    end

    always_ff @(posedge clk) begin
        picture_done <= 0;
        if (reset) begin
            state <= HEAD;
            odd <= 0;
            after_escape <= 0;
            header_index <= 0;
            marker_index <= 0;
            zeros <= 0;
            sample_index <= 0;
            block_index <= 0;
            error <= 0;
        end else if (in_valid && in_ready) begin
            if (invalid_escape || in_last != (state == TAIL)) begin
                error <= 1;
            end else if (escape_byte) begin
                zeros <= 0;
                after_escape <= 1;
            end else if (state != SAMPLES && in_data != expected) begin
                error <= 1;
            end else begin
                after_escape <= 0;
                zeros <= state != HEAD && in_data == 0 ? zeros + 1'b1 : 2'd0;
                case (state)
                    HEAD: if (header_index == 26) begin
                        header_index <= 0;
                        state <= FIRST;
                    end else header_index <= header_index + 1'b1;
                    FIRST, NEXT: if (marker_index == (state == FIRST ? 2'd3 : 2'd1)) begin
                        marker_index <= 0;
                        state <= SAMPLES;
                    end else marker_index <= marker_index + 1'b1;
                    SAMPLES: if (sample_index == 383) begin
                        sample_index <= 0;
                        if (block_index == 13'(BLOCK_COUNT - 1)) begin
                            block_index <= 0;
                            state <= TAIL;
                        end else begin
                            block_index <= block_index + 1'b1;
                            state <= NEXT;
                        end
                    end else sample_index <= sample_index + 1'b1;
                    TAIL: begin
                        picture_done <= 1;
                        odd <= !odd;
                        state <= HEAD;
                    end
                    default: state <= HEAD;
                endcase
            end
        end
    end
endmodule
