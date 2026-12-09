`timescale 1ns/1ps

// CABAC interval update and RBSP final one/zero padding. The syntax source
// owns context adaptation. An Annex B wrapper owns emulation prevention.
module hevc_cabac_writer #(
    parameter int MAX_DEFERRED_BITS = 18
) (
    input  logic clk, reset, start,
    input  logic bin_valid,
    output logic bin_ready,
    input  logic [1:0] bin_mode,
    input  logic [5:0] bin_probability,
    input  logic bin_mps, bin_data,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last,
    output logic error
);
    localparam logic [31:0] LPS [0:63] = '{
        32'h80b0d0f0,
        32'h80a7c5e3,
        32'h809ebbd8,
        32'h7b96b2cd,
        32'h748ea9c3,
        32'h6f87a0b9,
        32'h698098af,
        32'h647a90a6,
        32'h5f74899e,
        32'h5a6e8296,
        32'h55687b8e,
        32'h51637587,
        32'h4d5e6f80,
        32'h4959697a,
        32'h45556474,
        32'h42505f6e,
        32'h3e4c5a68,
        32'h3b485663,
        32'h3845515e,
        32'h35414d59,
        32'h333e4955,
        32'h303b4550,
        32'h2e38424c,
        32'h2b353f48,
        32'h29323b45,
        32'h27303841,
        32'h252d363e,
        32'h232b333b,
        32'h21293038,
        32'h20272e35,
        32'h1e252b32,
        32'h1d232930,
        32'h1b21272d,
        32'h1a1f252b,
        32'h181e2329,
        32'h171c2127,
        32'h161b2025,
        32'h151a1e23,
        32'h14181d21,
        32'h13171b1f,
        32'h12161a1e,
        32'h1115191c,
        32'h1014171b,
        32'h0f131619,
        32'h0e121518,
        32'h0e111417,
        32'h0d101316,
        32'h0c0f1215,
        32'h0c0e1114,
        32'h0b0e1013,
        32'h0b0d0f12,
        32'h0a0c0f11,
        32'h0a0c0e10,
        32'h090b0d0f,
        32'h090b0c0e,
        32'h080a0c0e,
        32'h08090b0d,
        32'h07090b0c,
        32'h07090a0c,
        32'h07080a0b,
        32'h0608090b,
        32'h0607090a,
        32'h06070809,
        32'h02020202
    };

    typedef enum logic [2:0] {IDLE, ACCEPT, DRAIN, FINISH, DRAIN_TAIL, TAIL_FIRST, TAIL_SECOND} state_t;
    state_t state;
    logic [8:0] range_q;
    logic [31:0] low_q;
    logic [4:0] room_q;
    logic [7:0] deferred_byte;
    logic [MAX_DEFERRED_BITS-1:0] deferred_count, drain_count;
    logic [7:0] drain_byte, drain_fill;
    logic final_bin;
    logic [15:0] tail_word;
    logic tail_double;

    logic [31:0] lps_row, bin_low, normalized_low;
    logic [8:0] lps_width, bin_width, normalized_width, lead;
    logic [2:0] shift;
    logic [4:0] room_after_bin, room_with_byte, tail_bits;
    logic finish_carry;
    logic [31:0] finish_masked_low;

    assign lps_row = LPS[bin_probability];
    always_comb begin
        case (range_q[7:6])
            2'd0: lps_width = {1'b0, lps_row[31:24]};
            2'd1: lps_width = {1'b0, lps_row[23:16]};
            2'd2: lps_width = {1'b0, lps_row[15:8]};
            default: lps_width = {1'b0, lps_row[7:0]};
        endcase

        bin_width = range_q;
        bin_low = low_q;
        case (bin_mode)
            2'd0: begin
                bin_width = range_q - lps_width;
                if (bin_data != bin_mps) begin
                    bin_low = low_q + {23'd0, bin_width};
                    bin_width = lps_width;
                end
            end
            2'd1: bin_low = (low_q << 1) + (bin_data ? {23'd0, range_q} : 32'd0);
            2'd2: begin
                bin_width = range_q - 9'd2;
                if (bin_data) begin
                    bin_low = low_q + {23'd0, bin_width};
                    bin_width = 9'd2;
                end
            end
            default: ;
        endcase

        if      (bin_width[8]) shift = 0;
        else if (bin_width[7]) shift = 1;
        else if (bin_width[6]) shift = 2;
        else if (bin_width[5]) shift = 3;
        else if (bin_width[4]) shift = 4;
        else if (bin_width[3]) shift = 5;
        else if (bin_width[2]) shift = 6;
        else                   shift = 7;
        normalized_width = bin_width << shift;
        normalized_low = bin_low << shift;
        room_after_bin = room_q - {2'd0, shift} - {4'd0, bin_mode == 2'd1};
        room_with_byte = room_after_bin + 5'd8;
        lead = 9'(normalized_low >> (5'd24 - room_after_bin));

        finish_carry = 1'(low_q >> (6'd32 - {1'b0, room_q}));
        finish_masked_low = low_q & (32'hffffffff >> room_q);
        tail_bits = 5'd24 - room_q;

        bin_ready = !reset && !start && state == ACCEPT;
        byte_valid = !reset && !start &&
                     (state == DRAIN || state == DRAIN_TAIL || state == TAIL_FIRST || state == TAIL_SECOND);
        byte_last = byte_valid && (state == TAIL_SECOND || (state == TAIL_FIRST && !tail_double));
        case (state)
            DRAIN, DRAIN_TAIL: byte_data = drain_byte;
            TAIL_FIRST: byte_data = tail_word[15:8];
            default: byte_data = tail_word[7:0];
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            error <= 0;
        end else if (start) begin
            range_q <= 9'd510;
            low_q <= 0;
            room_q <= 5'd23;
            final_bin <= 0;
            deferred_byte <= 8'hff;
            deferred_count <= 0;
            state <= ACCEPT;
            error <= 0;
        end else begin
            case (state)
                ACCEPT: if (bin_valid) begin
                    if (bin_mode == 3 || (bin_mode == 0 && bin_probability == 63)) begin
                        error <= 1;
                        state <= IDLE;
                    end else begin
                        range_q <= normalized_width;
                        room_q <= room_after_bin;
                        low_q <= normalized_low;
                        final_bin <= bin_mode == 2 && bin_data;
                        if (bin_mode == 2 && bin_data) state <= FINISH;
                        if (room_after_bin < 12) begin
                            room_q <= room_with_byte;
                            low_q <= normalized_low & (32'hffffffff >> room_with_byte);
                            if (lead == 9'h0ff) begin
                                if (&deferred_count) begin
                                    error <= 1;
                                    state <= IDLE;
                                end else deferred_count <= deferred_count + 1'b1;
                            end else begin
                                deferred_byte <= lead[7:0];
                                deferred_count <= 1;
                                if (deferred_count != 0) begin
                                    drain_count <= deferred_count;
                                    drain_byte <= deferred_byte + {7'd0, lead[8]};
                                    drain_fill <= lead[8] ? 8'h00 : 8'hff;
                                    state <= DRAIN;
                                end
                            end
                        end
                    end
                end
                DRAIN, DRAIN_TAIL: if (byte_ready) begin
                    if (drain_count == 1) begin
                        if (state == DRAIN_TAIL) state <= TAIL_FIRST;
                        else if (final_bin) state <= FINISH;
                        else state <= ACCEPT;
                    end else begin
                        drain_count <= drain_count - 1'b1;
                        drain_byte <= drain_fill;
                    end
                end
                FINISH: begin
                    tail_word <= ({finish_masked_low[22:8], 1'b1}) << (5'd15 - tail_bits);
                    tail_double <= tail_bits >= 8;
                    if (deferred_count == 0) state <= TAIL_FIRST;
                    else begin
                        drain_count <= deferred_count;
                        drain_byte <= deferred_byte + {7'd0, finish_carry};
                        drain_fill <= finish_carry ? 8'h00 : 8'hff;
                        state <= DRAIN_TAIL;
                    end
                end
                TAIL_FIRST: if (byte_ready) state <= tail_double ? TAIL_SECOND : IDLE;
                TAIL_SECOND: if (byte_ready) state <= IDLE;
                default: ;
            endcase
        end
    end
endmodule
