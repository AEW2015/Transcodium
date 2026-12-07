// JPEG-LS scan bytes. The byte following FF carries seven bits and a zero MSB.
module jpegls_entropy_bytes (
    input  logic        clk, rst,
    input  logic        chunk_valid,
    output logic        chunk_ready,
    input  logic [31:0] chunk_bits,
    input  logic [5:0]  chunk_count,
    input  logic        flush_valid,
    output logic        flush_ready,
    output logic        done,
    output logic        byte_valid,
    input  logic        byte_ready,
    output logic [7:0]  byte_data
);
    logic [38:0] bits, mask;
    logic [5:0] count, capacity;
    logic need_zero_msb, closing;
    logic [7:0] next_bits;

    assign capacity = need_zero_msb ? 6'd7 : 6'd8;
    assign flush_ready = !rst && !closing && count < capacity;
    assign chunk_ready = flush_ready && !flush_valid;
    assign byte_valid = !rst && count >= capacity;
    assign next_bits = 8'(bits >> (count - capacity));
    assign byte_data = need_zero_msb ? {1'b0, next_bits[6:0]} : next_bits;
    assign mask = (39'd1 << count) - 39'd1;

    always_ff @(posedge clk) begin
        if (rst) begin
            bits <= 0;
            count <= 0;
            need_zero_msb <= 0;
            closing <= 0;
            done <= 0;
        end else begin
            done <= 0;
            if (byte_valid && byte_ready) begin
                count <= count - capacity;
                need_zero_msb <= byte_data == 8'hff;
            end else if (closing && count == 0 && !need_zero_msb) begin
                closing <= 0;
                done <= 1;
            end else if ((closing || (flush_valid && flush_ready)) && count < capacity) begin
                closing <= 1;
                if (count != 0 || need_zero_msb) begin
                    bits <= (bits & mask) << (capacity - count);
                    count <= capacity;
                end
            end else if (chunk_valid && chunk_ready) begin
                bits <= ((bits & mask) << chunk_count) | {7'd0, chunk_bits};
                count <= count + chunk_count;
            end
        end
    end
endmodule
