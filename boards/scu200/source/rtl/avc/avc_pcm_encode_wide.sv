`timescale 1ns/1ps

// Same Annex B I_PCM profile as avc_pcm_encode. Consume an aligned four-byte
// sample word and offer one or two stream bytes, with the low byte first.
module avc_pcm_encode_wide (
    input logic clk, reset,
    input logic in_valid,
    input logic [31:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last,
    output logic [1:0] out_count,
    output logic [15:0] out_data
);
    import avc_pcm_profile::*;
    typedef enum logic [2:0] {IDLE, HEAD, FIRST, NEXT, SAMPLES, TAIL} state_t;
    state_t state;
    logic odd;
    logic [4:0] header_index;
    logic [1:0] marker_index, zeros, lane;
    logic [8:0] sample_index;
    logic [12:0] block_index;
    logic [7:0] first, second;
    logic [1:0] first_zeros, next_zeros, used;
    logic advance_control;
    wire [2:0] next_lane = 3'(lane) + 3'(used);
    wire [8:0] next_sample = sample_index + 9'(used);
    wire transfer = out_valid && out_ready;

    function automatic logic [1:0] zero_run(input logic [1:0] prior, input logic [7:0] value);
        return value == 0 ? prior + 1'b1 : 2'd0;
    endfunction

    always_comb begin
        case (state)
            HEAD: first = prefix_byte(header_index);
            FIRST: first = first_byte(odd, marker_index);
            NEXT: first = marker_index == 0 ? 8'h0d : 8'h00;
            SAMPLES: first = in_data[8*lane+:8];
            default: first = 8'h80;
        endcase
        second = in_data[8*(lane+2'd1)+:8];
        first_zeros = state == HEAD ? 2'd0 : zero_run(zeros, first);
        next_zeros = first_zeros;
        out_data = {8'd0, first};
        out_count = 1;
        used = state == SAMPLES ? 1 : 0;
        advance_control = 1;
        if (state != HEAD && zeros == 2 && first < 4) begin
            out_data[7:0] = 8'h03;
            next_zeros = 0;
            if (state == SAMPLES) begin
                out_count = 2;
                out_data[15:8] = first;
                next_zeros = zero_run(0, first);
            end else advance_control = 0;
        end else if (state == SAMPLES && lane != 3) begin
            out_count = 2;
            if (first_zeros == 2 && second < 4) begin
                out_data[15:8] = 8'h03;
                next_zeros = 0;
            end else begin
                out_data[15:8] = second;
                used = 2;
                next_zeros = zero_run(first_zeros, second);
            end
        end
    end

    assign out_valid = !reset && state != IDLE && (state != SAMPLES || in_valid);
    assign out_last = out_valid && state == TAIL;
    assign in_ready = transfer && state == SAMPLES && next_lane == 4;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            odd <= 0;
            header_index <= 0;
            marker_index <= 0;
            zeros <= 0;
            lane <= 0;
            sample_index <= 0;
            block_index <= 0;
        end else if (state == IDLE) begin
            if (in_valid) state <= HEAD;
        end else if (transfer) begin
            zeros <= next_zeros;
            case (state)
                HEAD: if (header_index == 26) begin
                    header_index <= 0;
                    state <= FIRST;
                end else header_index <= header_index + 1'b1;
                FIRST, NEXT: if (advance_control) begin
                    if (marker_index == (state == FIRST ? 2'd3 : 2'd1)) begin
                        marker_index <= 0;
                        state <= SAMPLES;
                    end else marker_index <= marker_index + 1'b1;
                end
                SAMPLES: begin
                    lane <= next_lane[1:0];
                    sample_index <= next_sample;
                    if (next_sample == 384) begin
                        sample_index <= 0;
                        if (block_index == 13'(BLOCK_COUNT - 1)) begin
                            block_index <= 0;
                            state <= TAIL;
                        end else begin
                            block_index <= block_index + 1'b1;
                            state <= NEXT;
                        end
                    end
                end
                TAIL: begin
                    odd <= !odd;
                    state <= IDLE;
                end
                default: state <= IDLE;
            endcase
        end
    end
endmodule
