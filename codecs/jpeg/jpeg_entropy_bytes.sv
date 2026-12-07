// Right-aligned input chunks, MSB first. JPEG uses FF/00 stuffing in the scan.
module jpeg_entropy_bytes (
    input  logic        clk, rst,
    input  logic        chunk_valid,
    output logic        chunk_ready,
    input  logic [19:0] chunk_bits,
    input  logic [4:0]  chunk_count,
    input  logic        flush_valid,
    output logic        flush_ready,
    output logic        done,
    output logic        byte_valid,
    input  logic        byte_ready,
    output logic [7:0]  byte_data
);
    // At most 7 old bits and one 20-bit input chunk occupy the register.
    logic [26:0] bits;
    logic [4:0] count;
    logic stuff, closing;
    logic [4:0] shift;
    logic [26:0] occupancy_mask;
    logic [7:0] padding;

    assign flush_ready = !rst && !closing && !stuff && count < 8;
    assign chunk_ready = flush_ready && !flush_valid;
    assign byte_valid = !rst && (stuff || count >= 8);
    assign shift = count - 5'd8;
    assign byte_data = stuff ? 8'd0 : 8'(bits >> shift);
    assign occupancy_mask = (27'd1 << count) - 27'd1;
    assign padding = (8'd1 << (5'd8 - count)) - 8'd1;

    always_ff @(posedge clk) begin
        if (rst) begin
            count <= 0;
            bits <= 0;
            stuff <= 0;
            closing <= 0;
            done <= 0;
        end else begin
            done <= 0;
            if (byte_valid && byte_ready) begin
                if (stuff)
                    stuff <= 0;
                else begin
                    count <= count - 5'd8;
                    stuff <= byte_data == 8'hff;
                end
            end else if (closing && !stuff && count == 0) begin
                closing <= 0;
                done <= 1;
            end else if (flush_valid && flush_ready) begin
                closing <= 1;
                if (count != 0) begin
                    bits <= ((bits & occupancy_mask) << (5'd8 - count)) | {19'd0, padding};
                    count <= 8;
                end
            end else if (chunk_valid && chunk_ready) begin
                bits <= ((bits & occupancy_mask) << chunk_count) | {7'd0, chunk_bits};
                count <= count + chunk_count;
            end
        end
    end
endmodule
