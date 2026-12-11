// Assemble a packet from one or two consecutive bytes per transfer.
// The final byte of a pair can cross a 32-byte word boundary.
module result_pair_packet (
    input  logic         clk, reset,
    input  logic         pair_valid,
    output logic         pair_ready,
    input  logic [16:0]  pair_data,
    input  logic         pair_last,
    output logic         word_valid,
    input  logic         word_ready,
    output logic [255:0] word_data,
    output logic [31:0]  word_keep,
    output logic         word_last
);
    logic [263:0] data;
    logic [5:0] count;
    logic tail;

    assign word_valid = count >= 32 || tail;
    assign pair_ready = !word_valid;
    assign word_data = data[255:0];
    assign word_keep = count >= 32 ? '1 : (32'd1 << count) - 1'b1;
    assign word_last = tail && count <= 32;

    always_ff @(posedge clk) begin
        if (reset) begin
            count <= 0;
            tail <= 0;
        end else if (word_valid && word_ready) begin
            data[7:0] <= data[263:256];
            count <= {5'b0, count == 33};
            tail <= tail && count == 33;
        end else if (pair_valid && pair_ready) begin
            data[8*count +: 8] <= pair_data[7:0];
            if (pair_data[16])
                data[8*(count+6'd1) +: 8] <= pair_data[15:8];
            count <= count + (pair_data[16] ? 6'd2 : 6'd1);
            tail <= pair_last;
        end
    end
endmodule
