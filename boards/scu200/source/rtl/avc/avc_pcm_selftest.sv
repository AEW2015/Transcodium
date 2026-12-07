`timescale 1ns/1ps

// Bit-exact board smoke test using a generated macroblock stream. The encoded
// CRC is independently checked by the caller against the software fixture.
module avc_pcm_selftest (
    input logic clk, reset, start,
    output logic busy, done, passed,
    output logic [31:0] encoded_bytes, encoded_crc
);
    import avc_pcm_profile::*;
    localparam int SAMPLE_COUNT = BLOCK_COUNT * 384;
    logic [21:0] sent, received;
    logic [23:0] clocks;
    logic [31:0] crc;
    logic sample_ready, encoded_valid, encoded_ready, encoded_last;
    logic decoded_valid, picture_done, decode_error, mismatch;
    logic [7:0] encoded_data, decoded_data;

    function automatic logic [7:0] sample(input logic [3:0] index);
        case (index)
            0, 1, 2, 5, 6, 9, 10: return 0;
            3: return 1;
            4: return 2;
            7: return 3;
            8: return 4;
            default: return 8'h80 | {4'd0, index};
        endcase
    endfunction

    function automatic logic [31:0] crc_byte(input logic [31:0] previous, input logic [7:0] data);
        logic [31:0] next_crc;
        next_crc = previous ^ {24'd0, data};
        for (int index = 0; index < 8; ++index)
            next_crc = (next_crc >> 1) ^ (next_crc[0] ? 32'hedb88320 : 32'd0);
        return next_crc;
    endfunction

    avc_pcm_encode encoder (
        .clk, .reset(reset || !busy), .in_valid(busy && sent < 22'(SAMPLE_COUNT)),
        .in_data(sample(sent[3:0])), .in_ready(sample_ready),
        .out_ready(encoded_ready), .out_valid(encoded_valid),
        .out_last(encoded_last), .out_data(encoded_data)
    );
    avc_pcm_decode decoder (
        .clk, .reset(reset || !busy), .in_valid(encoded_valid), .in_last(encoded_last),
        .in_data(encoded_data), .in_ready(encoded_ready), .out_ready(1'b1),
        .out_valid(decoded_valid), .out_data(decoded_data), .picture_done, .error(decode_error)
    );

    assign encoded_crc = ~crc;
    always_ff @(posedge clk) begin
        done <= 0;
        if (reset) begin
            busy <= 0;
            passed <= 0;
            sent <= 0;
            received <= 0;
            clocks <= 0;
            encoded_bytes <= 0;
            crc <= '1;
            mismatch <= 0;
        end else if (start && !busy) begin
            busy <= 1;
            passed <= 0;
            sent <= 0;
            received <= 0;
            clocks <= 0;
            encoded_bytes <= 0;
            crc <= '1;
            mismatch <= 0;
        end else if (busy) begin
            clocks <= clocks + 1'b1;
            if (sample_ready) sent <= sent + 1'b1;
            if (encoded_valid && encoded_ready) begin
                encoded_bytes <= encoded_bytes + 1'b1;
                crc <= crc_byte(crc, encoded_data);
            end
            if (decoded_valid) begin
                received <= received + 1'b1;
                if (decoded_data != sample(received[3:0])) mismatch <= 1;
            end
            if (picture_done || decode_error || clocks == 24'd10000000) begin
                passed <= picture_done && !decode_error && !mismatch &&
                          sent == 22'(SAMPLE_COUNT) && received == 22'(SAMPLE_COUNT);
                busy <= 0;
                done <= 1;
            end
        end
    end
endmodule
