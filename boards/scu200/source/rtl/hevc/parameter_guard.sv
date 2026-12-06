`timescale 1ns/1ps
// Verify the parameter-set subset consumed by hevc_first_ctu. SPS prefix
// fields are decoded independently of level and VUI. Only the configured
// x265 PPS syntax is supported.
module hevc_parameter_guard #(
    parameter int WIDTH = 256,
    parameter int HEIGHT = 128,
    parameter int POC_BITS = 8
) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [7:0] in_data,
    input logic [5:0] in_nal_type,
    input logic in_first, in_last,
    output logic sps_supported, pps_supported
);
    typedef enum logic [4:0] {
        SPS_ID, CHROMA, PIC_WIDTH, PIC_HEIGHT, CROP, LUMA_DEPTH, CHROMA_DEPTH, POC_LENGTH,
        ORDERING, BUFFERING, REORDER, LATENCY, MIN_CU, CTU_DIFF, MIN_TU, TU_DIFF,
        INTER_DEPTH, INTRA_DEPTH, SCALING_LIST, AMP, SAO, PCM, RPS, LONG_TERM, TEMPORAL_MVP, TAIL
    } field_t;
    field_t field;

    logic [3:0] prefix_bytes, bits_remaining, zeroes, suffix_remaining;
    logic [7:0] buffer;
    logic [12:0] suffix, expected;
    logic [13:0] ue_value;
    logic [2:0] pps_index;
    logic prefix_ok, fields_ok, pps_ok, fixed_bit, check_value;

    // This PPS sets slot IDs and init QP delta to zero. It disables tiles,
    // WPP, transforms/quantization extensions, list modifications, weighted
    // prediction and deblocking. It uses one active reference by default.
    function automatic logic [7:0] pps_byte(input logic [2:0] index);
        case (index)
            0: return 8'hc0;
            1: return 8'h71;
            2: return 8'h81;
            3: return 8'ha4;
            4: return 8'h80;
            default: return 8'h00;
        endcase
    endfunction

    assign in_ready = !reset && bits_remaining == 0;
    assign ue_value = (14'd1 << zeroes) - 1'b1 + {suffix,buffer[7]};

    always_comb begin
        expected = 0;
        fixed_bit = 0;
        check_value = 1;
        case (field)
            CHROMA, MIN_CU, CTU_DIFF: expected = 1;
            PIC_WIDTH: expected = 13'(WIDTH);
            PIC_HEIGHT: expected = 13'(HEIGHT);
            POC_LENGTH: expected = 13'(POC_BITS - 4);
            TU_DIFF: expected = 3;
            CROP, SCALING_LIST, AMP, SAO, PCM, LONG_TERM, TEMPORAL_MVP:
                fixed_bit = 1;
            ORDERING: begin
                // The only sublayer is signaled for both flag values.
                fixed_bit = 1;
                check_value = 0;
            end
            BUFFERING, LATENCY: check_value = 0;
            default: ;
        endcase
    end

    task automatic next_field(input logic [13:0] value);
        logic value_matches;
        value_matches = !check_value || value == {1'b0,expected};
        fields_ok <= fields_ok && value_matches;
        if (field == TEMPORAL_MVP)
            sps_supported <= prefix_ok && fields_ok && value_matches;
        field <= field_t'(field + 1'b1);
        zeroes <= 0;
        suffix_remaining <= 0;
        suffix <= 0;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            sps_supported <= 0;
            pps_supported <= 0;
            bits_remaining <= 0;
            field <= TAIL;
            pps_index <= 0;
            prefix_bytes <= 0;
            prefix_ok <= 0;
            pps_ok <= 0;
        end else if (in_valid && in_ready) begin
            if (in_nal_type == 33) begin
                if (in_first) begin
                    // VPS zero and one progressive sublayer. The remaining
                    // profile_tier_level structure is 96 bits for one layer.
                    sps_supported <= 0;
                    prefix_ok <= in_data == 8'h01;
                    fields_ok <= 1;
                    prefix_bytes <= 1;
                    field <= SPS_ID;
                    zeroes <= 0;
                    suffix_remaining <= 0;
                    suffix <= 0;
                end else if (prefix_bytes < 13) begin
                    prefix_bytes <= prefix_bytes + 1'b1;
                    if (prefix_bytes == 1)
                        prefix_ok <= prefix_ok && in_data[7:6] == 0 && in_data[4:0] == 1;
                    if (prefix_bytes == 6)
                        prefix_ok <= prefix_ok && in_data[7:6] == 2'b10;
                end else if (field != TAIL) begin
                    buffer <= in_data;
                    bits_remaining <= 8;
                end
            end else if (in_nal_type == 34) begin
                if (in_first) begin
                    pps_supported <= 0;
                    pps_ok <= in_data == pps_byte(0);
                    pps_index <= 1;
                end else begin
                    pps_ok <= pps_ok && in_data == pps_byte(pps_index) && pps_index < 5;
                    if (pps_index < 5)
                        pps_index <= pps_index + 1'b1;
                    if (in_last)
                        pps_supported <= pps_ok && pps_index == 4 && in_data == pps_byte(4);
                end
            end
        end else if (bits_remaining != 0) begin
            buffer <= {buffer[6:0],1'b0};
            bits_remaining <= bits_remaining - 1'b1;
            if (field == TAIL)
                bits_remaining <= 0;
            else if (fixed_bit)
                next_field({13'b0,buffer[7]});
            else if (suffix_remaining != 0) begin
                suffix <= {suffix[11:0],buffer[7]};
                suffix_remaining <= suffix_remaining - 1'b1;
                if (suffix_remaining == 1)
                    next_field(ue_value);
            end else if (buffer[7]) begin
                if (zeroes == 0)
                    next_field(0);
                else
                    suffix_remaining <= zeroes;
            end else if (zeroes < 12)
                zeroes <= zeroes + 1'b1;
            else begin
                field <= TAIL;
                sps_supported <= 0;
            end
        end
    end
endmodule
