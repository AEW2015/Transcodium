// Adapt the residual encoder to the native P4 pixel and byte-word streams.
module p4v2_hevc_intra_residual_encoder_pack4 #(
    parameter int QP = 24,
    parameter int HEADER_BYTES = 93,
    parameter string HEADER_FILE = "codec-rtl/residual-header.hex"
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] pixels,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [31:0] byte_data,
    output logic [2:0] byte_count,
    output logic byte_last
);
    logic encoder_start_ready, raw_valid, raw_ready, raw_last;
    logic [7:0] raw_byte;
    logic pop_word;

    assign start_ready = !reset && encoder_start_ready && byte_count == 0;
    assign byte_valid = !reset && (byte_count == 4 || byte_last);
    assign pop_word = byte_valid && byte_ready;
    assign raw_ready = !reset && (!byte_valid || byte_ready);

    p4v2_hevc_intra_residual_encoder #(.QP(QP), .SAMPLE_BYTES(4),
                                  .HEADER_BYTES(HEADER_BYTES), .HEADER_FILE(HEADER_FILE)) encoder (
        .clk, .reset, .start_valid(start_valid && start_ready), .start_ready(encoder_start_ready),
        .sample_valid(pixel_valid), .sample_ready(pixel_ready), .sample_data(pixels),
        .byte_valid(raw_valid), .byte_ready(raw_ready), .byte_data(raw_byte), .byte_last(raw_last)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            byte_count <= 0;
            byte_data <= 0;
            byte_last <= 0;
        end else if (pop_word) begin
            byte_count <= raw_valid ? 3'd1 : 3'd0;
            byte_data <= raw_valid ? {24'b0, raw_byte} : 32'b0;
            byte_last <= raw_valid && raw_last;
        end else if (raw_valid && raw_ready) begin
            byte_data[8 * byte_count[1:0] +: 8] <= raw_byte;
            byte_count <= byte_count + 1'b1;
            byte_last <= raw_last;
        end
    end
endmodule
