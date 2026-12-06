`timescale 1ns/1ps

// Eight signed frequency coefficients per accepted row, in natural (v,u) order.
// Quantizer weights are already scaled by the expanded ProRes slice quantizer.
module prores_idct8 (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [7:0][15:0] in_level, in_weight,
    output logic out_valid,
    input logic out_ready,
    output logic [7:0][9:0] out_pixel,
    output logic out_last
);
    typedef enum logic [2:0] {
        LOAD_ROWS, DRAIN_ROWS, WAIT_OUTPUT, RUN_COLUMNS, DRAIN_COLUMNS
    } state_t;
    state_t state;
    logic [2:0] input_index, output_index;
    logic output_full;
    logic signed [15:0] transpose [0:7][0:7];
    logic [9:0] raster [0:7][0:7];

    logic have_vector, have_products, have_partials;
    logic vector_column, product_column, partial_column;
    logic [2:0] vector_index, product_index, partial_index;
    logic signed [15:0] vector [0:7];
    logic signed [31:0] product [0:3][0:7];
    logic signed [31:0] even_sum [0:3], odd_sum [0:3];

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

    assign in_ready = state == LOAD_ROWS;
    assign out_valid = output_full;
    assign out_last = output_full && output_index == 7;
    for (genvar x = 0; x < 8; x++) begin : out_bus
        assign out_pixel[x] = raster[output_index][x];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= LOAD_ROWS;
            input_index <= 0;
            output_index <= 0;
            output_full <= 0;
            have_vector <= 0;
            have_products <= 0;
            have_partials <= 0;
        end else begin
            have_vector <= 0;
            have_products <= have_vector;
            have_partials <= have_products;
            if (out_valid && out_ready) begin
                output_index <= output_index + 1'b1;
                if (out_last)
                    output_full <= 0;
            end

            case (state)
                LOAD_ROWS: if (in_valid) begin
                    have_vector <= 1;
                    vector_index <= input_index;
                    vector_column <= 0;
                    for (int k = 0; k < 8; k++)
                        vector[k] <= $signed(in_level[k]) * $signed(in_weight[k]);
                    input_index <= input_index + 1'b1;
                    if (input_index == 7)
                        state <= DRAIN_ROWS;
                end
                WAIT_OUTPUT: if (!output_full)
                    state <= RUN_COLUMNS;
                RUN_COLUMNS: begin
                    have_vector <= 1;
                    vector_index <= input_index;
                    vector_column <= 1;
                    // Match the signed 16-bit first-row bias in the software IDCT.
                    vector[0] <= transpose[0][input_index] + 16'sd8192;
                    for (int k = 1; k < 8; k++)
                        vector[k] <= transpose[k][input_index];
                    input_index <= input_index + 1'b1;
                    if (input_index == 7)
                        state <= DRAIN_COLUMNS;
                end
                default: ;  // Wait for the last vector to exit the pipeline.
            endcase

            if (have_vector) begin
                product_index <= vector_index;
                product_column <= vector_column;
                for (int x = 0; x < 4; x++)
                    for (int k = 0; k < 8; k++)
                        product[x][k] <= vector[k] * weight(x, k);
            end

            if (have_products) begin
                partial_index <= product_index;
                partial_column <= product_column;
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
                        raster[x][partial_index] <= round_column(even_sum[x] + odd_sum[x]);
                        raster[7-x][partial_index] <= round_column(even_sum[x] - odd_sum[x]);
                    end else begin
                        transpose[partial_index][x] <= round_row(even_sum[x] + odd_sum[x]);
                        transpose[partial_index][7-x] <= round_row(even_sum[x] - odd_sum[x]);
                    end
                end
                if (partial_index == 7) begin
                    if (partial_column) begin
                        output_full <= 1;
                        state <= LOAD_ROWS;
                    end else begin
                        state <= output_full ? WAIT_OUTPUT : RUN_COLUMNS;
                    end
                end
            end
        end
    end
endmodule
