`timescale 1ns/1ps
// Specialization of quality90/worker.sv for continuous intra input.
// stage.py inserts the same Q80 transforms, constants and pipeline control.
module su65_intra_worker (
    input logic clk, reset, start_valid, chroma,
    output logic start_ready,
    input logic [7:0] dc_pixel,
    input logic row_valid,
    input logic [127:0] pixels,
    output logic level_valid,
    input logic level_ready,
    output logic [287:0] level_values,
    output logic result_valid,
    output logic [11:0] bottom_sum, right_sum
);
    localparam logic [14:0] round_dc=37, round_ac=43, quant_dc=885, quant_ac=753,
                            dequant_dc=74, dequant_ac=87;
    typedef enum logic [3:0] {IDLE, LOAD, COLUMN, ROW_PASS, INVERSE, AVERAGE,
                              EMIT, COMMIT, RESULT} state_t;
    state_t state;
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    logic [3:0] load_y, store_y;
    logic [127:0] src_q;
    logic store;
    logic signed [8:0] residuals [0:15][0:15];
    logic signed [8:0] difference [0:15];
    always_ff @(posedge clk) begin
        store <= !reset && row_valid;
        src_q <= pixels;
        store_y <= load_y;
    end
    for (genvar j=0; j<16; j++) begin
        assign difference[j] = $signed({1'b0,src_q[j*8+:8]}) - $signed({1'b0,dc_pixel});
        for (genvar k=0; k<16; k++) begin
            always_ff @(posedge clk)
                if (store && store_y == k) residuals[k][j] <= difference[j];
        end
    end

    // @TRANSFORM@

    // IDCT results arrive one column at a time. Save just the two edges
    // needed for DC prediction. Chroma has a uniform reconstructed delta.
    logic signed [12:0] bottom [0:15], right [0:15];
    logic [3:0] coeff_y;
    always_ff @(posedge clk) if (state == INVERSE && i_out) begin
        bottom[retired] <= 13'((19'(i_result[15])+19'sd8) >>> 4);
        if (&retired) for (int j=0; j<16; j++)
            right[j] <= 13'((19'(i_result[j])+19'sd8) >>> 4);
    end
    function automatic logic [7:0] reconstruct(input logic signed [12:0] delta);
        logic signed [13:0] sum;
        sum = 14'(delta) + $signed({6'd0,dc_pixel});
        return sum < 0 ? 8'd0 : sum > 255 ? 8'd255 : sum[7:0];
    endfunction

    assign level_valid = state == EMIT && !reset;
    assign start_ready = state == IDLE && !reset;
    assign result_valid = state == RESULT && !reset;
    assign level_values[287:126] = 0;
    for (genvar j=0; j<7; j++) begin : rows
        wire signed [9:0] luma = levels[coeff_y[2:0]][j*10+:10];
        assign level_values[j*18+:18] = chroma ?
            ((coeff_y==0 && j==0) ? 18'(uv_level) : 18'd0) :
            (coeff_y < 7 ? 18'(luma) : 18'd0);
    end

    logic [7:0] bottom_pixel, right_pixel;
    logic add_edges;
    always_ff @(posedge clk) begin
        add_edges <= level_valid && level_ready;
        bottom_pixel <= reconstruct(chroma ? 13'(uv_delta) : bottom[coeff_y]);
        right_pixel <= reconstruct(chroma ? 13'(uv_delta) : right[coeff_y]);
        if (reset) state <= IDLE;
        else begin
            if (add_edges) begin
                bottom_sum <= bottom_sum + 12'(bottom_pixel);
                right_sum <= right_sum + 12'(right_pixel);
            end
            case (state)
                IDLE: if (start_valid) begin
                    load_y <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    issue <= 0;
                    retired <= 0;
                    quantized_row <= 0;
                    ir_row <= 0;
                    coeff_y <= 0;
                    state <= LOAD;
                end
                LOAD: if (row_valid) begin
                    load_y <= load_y + 1'b1;
                    if (load_y == last) state <= chroma ? AVERAGE : COLUMN;
                end
                // @PASSES@
                EMIT: if (level_ready) begin
                    coeff_y <= coeff_y + 1'b1;
                    if (coeff_y == last) state <= COMMIT;
                end
                COMMIT: state <= RESULT;
                RESULT: state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
