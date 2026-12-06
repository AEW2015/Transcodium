`timescale 1ns/1ps

// Interleave row and column vectors from successive blocks on one IDCT
// datapath. Two transpose banks and two raster banks allow overlap and
// keep the input and output handshakes independent.
module prores_idct8_interleaved (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [7:0][15:0] in_level, in_weight,
    output logic out_valid,
    input logic out_ready,
    output logic [7:0][9:0] out_pixel,
    output logic out_last
);
    logic signed [15:0] transpose [0:1][0:7][0:7];
    logic [9:0] raster [0:1][0:7][0:7];
    logic [1:0] transpose_busy, transpose_complete, raster_busy, raster_complete;
    logic input_bank, column_bank, raster_write_bank, raster_read_bank;
    logic [2:0] input_row, column_index, output_row;
    logic running_columns;

    logic have_vector, have_products, have_partials;
    logic vector_column, product_column, partial_column;
    logic vector_bank, product_bank, partial_bank;
    logic [2:0] vector_index, product_index, partial_index;
    logic signed [15:0] vector [0:7];
    logic signed [31:0] product [0:3][0:7];
    logic signed [31:0] even_sum [0:3], odd_sum [0:3];

    wire start_columns = !running_columns && transpose_complete[column_bank] &&
                         !raster_busy[raster_write_bank];
    wire issue_column = start_columns || running_columns;
    wire issue_row = in_valid && in_ready;

    // The first four basis rows determine the last four by odd-term reflection.
    function automatic logic signed [15:0] weight(input int x, k);
        if (k == 0)
            return 16'sd16384;
        case (x)
            0: case (k)
                1: return 16'sd22725;
                2: return 16'sd21407;
                3: return 16'sd19265;
                4: return 16'sd16384;
                5: return 16'sd12873;
                6: return 16'sd8867;
                default: return 16'sd4520;
            endcase
            1: case (k)
                1: return 16'sd19265;
                2: return 16'sd8867;
                3: return -16'sd4520;
                4: return -16'sd16384;
                5: return -16'sd22725;
                6: return -16'sd21407;
                default: return -16'sd12873;
            endcase
            2: case (k)
                1: return 16'sd12873;
                2: return -16'sd8867;
                3: return -16'sd22725;
                4: return -16'sd16384;
                5: return 16'sd4520;
                6: return 16'sd21407;
                default: return 16'sd19265;
            endcase
            default: case (k)
                1: return 16'sd4520;
                2: return -16'sd21407;
                3: return -16'sd12873;
                4: return 16'sd16384;
                5: return 16'sd19265;
                6: return -16'sd8867;
                default: return -16'sd22725;
            endcase
        endcase
    endfunction

    function automatic logic signed [15:0] round_row(input logic signed [31:0] sum);
        logic signed [31:0] rounded;
        rounded = (sum + 32'sd16384) >>> 15;
        return rounded[15:0];
    endfunction

    function automatic logic [9:0] round_column(input logic signed [31:0] sum);
        logic signed [31:0] rounded;
        rounded = (sum + 32'sd131072) >>> 18;
        if (rounded < 32'sd4)
            return 10'd4;
        if (rounded > 32'sd1019)
            return 10'd1019;
        return rounded[9:0];
    endfunction

    assign in_ready = !issue_column && (input_row != 0 || !transpose_busy[input_bank]);
    assign out_valid = raster_complete[raster_read_bank];
    assign out_last = out_valid && output_row == 7;
    for (genvar x = 0; x < 8; x++) begin : out_bus
        assign out_pixel[x] = raster[raster_read_bank][output_row][x];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            transpose_busy <= 0;
            transpose_complete <= 0;
            raster_busy <= 0;
            raster_complete <= 0;
            input_bank <= 0;
            column_bank <= 0;
            raster_write_bank <= 0;
            raster_read_bank <= 0;
            input_row <= 0;
            column_index <= 0;
            output_row <= 0;
            running_columns <= 0;
            have_vector <= 0;
            have_products <= 0;
            have_partials <= 0;
        end else begin
            have_vector <= issue_row || issue_column;
            have_products <= have_vector;
            have_partials <= have_products;

            if (out_valid && out_ready) begin
                output_row <= output_row + 1'b1;
                if (out_last) begin
                    raster_busy[raster_read_bank] <= 0;
                    raster_complete[raster_read_bank] <= 0;
                    raster_read_bank <= !raster_read_bank;
                end
            end

            if (issue_column) begin
                vector_index <= column_index;
                vector_column <= 1;
                vector_bank <= raster_write_bank;
                // Match the signed 16-bit first-row bias in the software IDCT.
                vector[0] <= transpose[column_bank][0][column_index] + 16'sd8192;
                for (int k = 1; k < 8; k++)
                    vector[k] <= transpose[column_bank][k][column_index];
                if (start_columns)
                    raster_busy[raster_write_bank] <= 1;
                column_index <= column_index + 1'b1;
                running_columns <= column_index != 7;
                if (column_index == 7) begin
                    transpose_busy[column_bank] <= 0;
                    transpose_complete[column_bank] <= 0;
                    column_bank <= !column_bank;
                    raster_write_bank <= !raster_write_bank;
                end
            end else if (issue_row) begin
                vector_index <= input_row;
                vector_column <= 0;
                vector_bank <= input_bank;
                for (int k = 0; k < 8; k++)
                    vector[k] <= $signed(in_level[k]) * $signed(in_weight[k]);
                if (input_row == 0)
                    transpose_busy[input_bank] <= 1;
                input_row <= input_row + 1'b1;
                if (input_row == 7)
                    input_bank <= !input_bank;
            end

            if (have_vector) begin
                product_index <= vector_index;
                product_column <= vector_column;
                product_bank <= vector_bank;
                for (int x = 0; x < 4; x++)
                    for (int k = 0; k < 8; k++)
                        product[x][k] <= vector[k] * weight(x, k);
            end

            if (have_products) begin
                partial_index <= product_index;
                partial_column <= product_column;
                partial_bank <= product_bank;
                for (int x = 0; x < 4; x++) begin
                    even_sum[x] <= (product[x][0] + product[x][2])
                                 + (product[x][4] + product[x][6]);
                    odd_sum[x] <= (product[x][1] + product[x][3])
                                + (product[x][5] + product[x][7]);
                end
            end

            if (have_partials) begin
                for (int x = 0; x < 4; x++) begin
                    if (partial_column) begin
                        raster[partial_bank][x][partial_index] <= round_column(even_sum[x] + odd_sum[x]);
                        raster[partial_bank][7-x][partial_index] <= round_column(even_sum[x] - odd_sum[x]);
                    end else begin
                        transpose[partial_bank][partial_index][x] <= round_row(even_sum[x] + odd_sum[x]);
                        transpose[partial_bank][partial_index][7-x] <= round_row(even_sum[x] - odd_sum[x]);
                    end
                end
                if (partial_index == 7) begin
                    if (partial_column)
                        raster_complete[partial_bank] <= 1;
                    else
                        transpose_complete[partial_bank] <= 1;
                end
            end
        end
    end
endmodule
