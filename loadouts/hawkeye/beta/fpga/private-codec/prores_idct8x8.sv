// Eight rows of weighted signed 16-bit coefficients form one 8x8 block.
// Coefficient i occupies bits [16*i +: 16]. Row zero comes first.
// Results leave one column at a time, pixel y in bits [10*y +: 10].
// The caller forms weighted coefficients as signed16(quantized * weight * qScale).
// No reset is applied to the arithmetic datapath or the transpose buffers.
module p4v2_prores_idct8x8 (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic [127:0] in_weighted,
    output logic out_valid,
    input  logic out_ready,
    output logic [79:0] out_samples,
    output logic [2:0] out_col,
    output logic out_last
);
    logic row_valid, row_ready;
    logic column_valid, column_ready;
    logic [127:0] row_values, column_values, transformed;
    logic write_slot, read_slot;
    logic [1:0] filled;
    logic [2:0] write_row, read_col;
    logic [15:0] transpose [2][8][8];

    p4v2_prores_idct8_1d #(.SHIFT(15)) horizontal (
        .clk, .rst, .in_valid, .in_ready, .in_values(in_weighted),
        .out_valid(row_valid), .out_ready(row_ready), .out_values(row_values)
    );
    p4v2_prores_idct8_1d #(.SHIFT(18)) vertical (
        .clk, .rst, .in_valid(column_valid), .in_ready(column_ready), .in_values(column_values),
        .out_valid, .out_ready, .out_values(transformed)
    );

    assign row_ready = !filled[write_slot];
    assign column_valid = filled[read_slot];
    assign out_last = out_valid && out_col == 3'd7;
    for (genvar i = 0; i < 8; i++) begin : transpose_lane
        logic signed [15:0] sample_value;
        assign column_values[16*i +: 16] = transpose[read_slot][i][read_col];
        assign sample_value = $signed(transformed[16*i +: 16]);
        assign out_samples[10*i +: 10] = sample_value < 16'sd4 ? 10'd4
                                     : (sample_value > 16'sd1019 ? 10'd1019 : sample_value[9:0]);
        always_ff @(posedge clk) begin
            if (row_valid && row_ready) begin
                // Restoring the 10-bit DC bias at the 16-bit row boundary.
                transpose[write_slot][write_row][i] <=
                    row_values[16*i +: 16] + (write_row == 0 ? 16'd8192 : 16'd0);
            end
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            filled <= 2'b00;
            write_slot <= 1'b0;
            read_slot <= 1'b0;
            write_row <= 0;
            read_col <= 0;
            out_col <= 0;
        end else begin
            if (row_valid && row_ready) begin
                write_row <= write_row + 1'b1;
                if (write_row == 3'd7) begin
                    filled[write_slot] <= 1'b1;
                    write_slot <= !write_slot;
                end
            end
            if (column_valid && column_ready) begin
                read_col <= read_col + 1'b1;
                if (read_col == 3'd7) begin
                    filled[read_slot] <= 1'b0;
                    read_slot <= !read_slot;
                end
            end
            if (out_valid && out_ready)
                out_col <= out_col + 1'b1;
        end
    end
endmodule
