// SPDX-License-Identifier: 0BSD
// Collect diagnostics at the codec input handshake without changing ready
// or valid. The first fault freezes the report until explicit reset.
module avant_prores_av1_diag (
    input logic clk, reset, accept, in_last, output_last, picture_committed,
    input logic [7:0] in_data,
    input logic [3:0] decoder_status_code,
    input logic [27:0] decoder_diagnostics,
    input logic [415:0] slice_fault,
    input logic [8:0][31:0] stage_trace,
    input logic [4:0] profile_index,
    output logic [31:0] profile_word,
    output logic fault_locked
);
    logic [31:0] crc, first_word, second_word;
    logic [22:0] count;
    logic [23:0] geometry;
    logic [3:0] decoder_status;
    logic restart, saw_last, saw_commit, saw_status, saw_owned, decoder_error, video_error;
    logic crc_pending, crc_reseed;
    logic [7:0] crc_data;
    wire next_picture = restart && accept && !fault_locked;

    function automatic logic [31:0] crc32_byte(input logic [31:0] initial_crc, input logic [7:0] data);
        logic [31:0] value;
        value = initial_crc ^ 32'(data);
        for (int bit_index = 0; bit_index < 8; bit_index++)
            value = (value >> 1) ^ (value[0] ? 32'hedb88320 : 32'd0);
        return value;
    endfunction

    // Register the accepted byte before the parallel CRC update. A pending
    // last byte is still included if the codec faults on the following clock.
    always_ff @(posedge clk) begin
        if (reset) begin
            crc <= 32'hffffffff;
            crc_pending <= 0;
        end else begin
            crc_pending <= accept && !fault_locked;
            if (accept && !fault_locked) begin
                crc_data <= in_data;
                crc_reseed <= next_picture;
            end
            if (crc_pending)
                crc <= crc32_byte(crc_reseed ? 32'hffffffff : crc, crc_data);
        end
    end

    always_ff @(posedge clk) begin
        if (reset || next_picture) begin
            count <= next_picture && !reset ? 23'd1 : 23'd0;
            first_word <= next_picture && !reset ? {24'd0, in_data} : 32'd0;
            second_word <= 0;
            geometry <= 0;
            decoder_status <= 0;
            restart <= 0;
            saw_last <= next_picture && !reset && in_last;
            saw_commit <= 0;
            saw_status <= 0;
            saw_owned <= 0;
            decoder_error <= 0;
            video_error <= 0;
            fault_locked <= 0;
        end else if (!fault_locked) begin
            if (accept) begin
                count <= count + 1'b1;
                if (count < 4)
                    first_word[8*count[1:0]+:8] <= in_data;
                else if (count < 8)
                    second_word[8*count[1:0]+:8] <= in_data;
                if (in_last)
                    saw_last <= 1;
            end
            if (decoder_diagnostics[3]) begin
                saw_owned <= 1;
                geometry <= decoder_diagnostics[27:4];
            end
            if (decoder_diagnostics[2] && !saw_status) begin
                saw_status <= 1;
                decoder_status <= decoder_status_code;
            end
            decoder_error <= decoder_error || decoder_diagnostics[1];
            video_error <= video_error || decoder_diagnostics[0];
            fault_locked <= |decoder_diagnostics[1:0];
            if (picture_committed)
                saw_commit <= 1;
            if (output_last)
                restart <= 1;
        end
    end

    always_comb begin
        case (profile_index)
            0: profile_word = 32'h31445641; // AVD1
            1: profile_word = {9'd0, count};
            2: profile_word = ~crc;
            3: profile_word = {22'd0, saw_owned, saw_last, saw_commit, saw_status,
                               video_error, decoder_error, decoder_status};
            4: profile_word = {8'd0, geometry};
            5: profile_word = first_word;
            6: profile_word = second_word;
            8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20:
                profile_word = slice_fault[32*(profile_index-5'd8)+:32];
            21, 22, 23, 24, 25, 26, 27, 28, 29:
                profile_word = stage_trace[profile_index-5'd21];
            default: profile_word = 0;
        endcase
    end
endmodule
