`timescale 1ns/1ps
// Fixed Q80. Keep the first seven frequency diagonals of the luma
// transform. No skipped motion blocks or time-dependent thresholds.
// PORTS is filled from the validated single-window worker.
module av1_block_recon_ddr (
    // PORTS
    typedef enum logic [3:0] {IDLE, REQUEST, RESPONSE, COLUMN, ROW_PASS,
                              INVERSE, AVERAGE, EMIT, COMMIT, RESULT} state_t;
    state_t state;
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    logic [3:0] load_y;
    wire accepted = response_valid && response_ready && !response_error;
    wire [127:0] pred = inter ? response_reference_pixels : {16{dc_pixel}};
    logic [127:0] pred_q, src_q;
    logic store;
    logic [3:0] store_y;
    (* ram_style="distributed" *) logic [127:0] predictions [0:15];
    logic signed [8:0] residuals [0:15][0:15];
    logic signed [8:0] difference [0:15];
    always_ff @(posedge clk) begin
        pred_q <= pred;
        src_q <= response_source_pixels;
        store <= !reset && accepted;
        store_y <= load_y;
        if (store) predictions[store_y] <= pred_q;
    end
    for (genvar j=0; j<16; j++) begin
        assign difference[j] = $signed({1'b0,src_q[j*8+:8]}) - $signed({1'b0,pred_q[j*8+:8]});
        for (genvar k=0; k<16; k++) begin
            always_ff @(posedge clk)
                if (store && store_y == k) residuals[k][j] <= difference[j];
        end
    end

    // One spatial average per chroma block. The table includes the actual
    // 8x8 forward, Q80 quantization and both inverse rounding steps.
    // ROM
    logic signed [11:0] sums [0:7];
    logic signed [12:0] pairs [0:3];
    logic signed [13:0] halves [0:1];
    logic signed [14:0] total;
    logic signed [8:0] mean;
    logic signed [9:0] uv_level, uv_delta;
    always_ff @(posedge clk) begin
        for (int j=0; j<8; j++) begin
            if (state == IDLE) sums[j] <= 0;
            else if (store) sums[j] <= sums[j] + 12'(difference[j]);
        end
        for (int j=0;j<4;j++) pairs[j] <= 13'(sums[2*j]) + 13'(sums[2*j+1]);
        for (int j=0;j<2;j++) halves[j] <= 14'(pairs[2*j]) + 14'(pairs[2*j+1]);
        total <= 15'(halves[0]) + 15'(halves[1]);
        mean <= 9'((total + 15'sd32) >>> 6);
        {uv_level,uv_delta} <= constant_block[{1'b1,mean}];
    end

    // All transform passes use the pinned, pipelined libaom butterflies.
    // A separate vertical/horizontal phase lets synthesis remove unused
    // outputs of the forward transform and unused inputs of the inverse.
    logic [4:0] issue;
    logic [3:0] retired;
    logic f_in, f_row, i_in;
    wire f_out, i_out;
    wire f_issue = (state == COLUMN && !store && issue<16) || (state == ROW_PASS && issue<7);
    wire i_issue = state == INVERSE && issue<16;
    logic signed [17:0] f_data [0:15], i_data [0:15];
    wire signed [17:0] f_result [0:15], i_result [0:15];
    logic signed [13:0] vertical [0:15][0:6];
    logic signed [15:0] horizontal [0:6][0:15];
    logic [2:0] q_valid;
    logic [2:0] quantized_row;
    logic [2:0] ir_row;
    wire q_out = q_valid[2];
    wire [69:0] packed_levels;
    (* ram_style="distributed" *) logic [69:0] levels [0:7];
    function automatic logic signed [17:0] shift2(input logic signed [17:0] x);
        return 18'((19'(x)+19'sd2) >>> 2);
    endfunction
    function automatic logic signed [15:0] clip16(input logic signed [17:0] x);
        if (x>32767) return 16'sd32767;
        if (x< -32768) return -16'sd32768;
        return x[15:0];
    endfunction

    av1_fdct16_pipe forward_dct(clk, reset, f_in, f_row, f_data, f_out, f_result);
    av1_idct16_pipe inverse_dct(clk, reset, i_in, 1'b1, i_data, i_out, i_result);
    for (genvar j=0; j<16; j++) begin : vectors
        always_ff @(posedge clk) begin
            f_data[j] <= state == COLUMN ? 18'(residuals[j][issue[3:0]]) <<< 2 :
                         18'(vertical[j][issue[2:0]]);
            if (state == ROW_PASS && i_out)
                horizontal[ir_row][j] <= clip16(shift2(i_result[j]));
        end
        if (j < 7) begin : low
            wire signed [17:0] level, dequant;
            wire retain = quantized_row <= 3'(6-j);
            quant_lane quantize(clk, retired == 0 && j == 0, f_result[j],
                round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
                level, dequant);
            assign packed_levels[j*10+:10] = retain ? level[9:0] : 10'd0;
            always_ff @(posedge clk) begin
                if (state == COLUMN && f_out) vertical[retired][j] <= 14'(shift2(f_result[j]));
                i_data[j] <= state == INVERSE ? 18'(horizontal[j][issue[3:0]]) :
                             retain ? 18'(clip16(dequant)) : 18'sd0;
            end
        end else assign i_data[j] = 0;
    end
    always_ff @(posedge clk) begin
        f_in <= !reset && f_issue;
        f_row <= state == ROW_PASS;
        i_in <= !reset && (q_out || i_issue);
        if (reset || state == IDLE) q_valid <= 0;
        else q_valid <= {q_valid[1:0], state == ROW_PASS && f_out};
        if (q_out) levels[quantized_row] <= packed_levels;
    end

    // Transpose groups of four consecutive IDCT columns to a 32-bit write.
    // The same global enable stalls data, address and valid on backpressure.
    logic [3:0] emit_y, coeff_y, y1, y2;
    logic [1:0] emit_x, x1, x2;
    logic issued_words, done_words, done_levels;
    logic [2:0] valid;
    logic [127:0] p1;
    logic [31:0] p2;
    wire [1:0] last_x = last[3:2];
    wire advance = state == EMIT && (!valid[2] || write_ready);
    wire take = write_valid && write_ready;
    assign write_valid = state == EMIT && valid[2] && !reset;
    assign level_valid = state == EMIT && !done_levels && !reset;
    assign start_ready = state == IDLE && !reset;
    assign read_valid = state == REQUEST && !reset;
    assign response_ready = state == RESPONSE && !reset;
    assign result_valid = state == RESULT && !reset;
    assign level_values[287:126] = 0;

    for (genvar j=0; j<7; j++) begin : rows
        wire signed [9:0] luma = levels[coeff_y[2:0]][j*10+:10];
        assign level_values[j*18+:18] = chroma ?
            ((coeff_y==0 && j==0) ? 18'(uv_level) : 18'd0) :
            (coeff_y < 7 ? 18'(luma) : 18'd0);
    end
    for (genvar lane=0; lane<4; lane++) begin : pixels
        logic signed [12:0] d1 [0:15], d2;
        for (genvar j=0; j<16; j++) begin : buffer
            (* ram_style="distributed" *) logic signed [12:0] deltas [0:3];
            always_ff @(posedge clk) begin
                if (state == INVERSE && i_out && retired[1:0] == lane)
                    deltas[retired[3:2]] <= 13'((19'(i_result[j])+19'sd8) >>> 4);
                if (advance) d1[j] <= deltas[emit_x];
            end
        end
        wire signed [13:0] sum = 14'(d2) + $signed({6'd0,p2[8*lane+:8]});
        always_ff @(posedge clk) if (advance) begin
            d2 <= chroma ? 13'(uv_delta) : d1[y1];
            write_word[lane*8+:8] <= sum<0 ? 8'd0 : sum>255 ? 8'd255 : sum[7:0];
        end
    end
    logic [8:0] lo, hi;
    logic add_bottom;
    always_ff @(posedge clk) begin
        if (advance) begin
            p1 <= predictions[emit_y];
            p2 <= p1[32*x1+:32];
            {x1,y1} <= {emit_x,emit_y};
            {x2,y2} <= {x1,y1};
            {write_col,write_row} <= {x2,2'b0,y2};
        end
        lo <= {1'b0,write_word[7:0]} + {1'b0,write_word[15:8]};
        hi <= {1'b0,write_word[23:16]} + {1'b0,write_word[31:24]};
        add_bottom <= take && write_row == last;
        if (reset) begin
            state <= IDLE;
            valid <= 0;
        end else begin
            if (add_bottom) bottom_sum <= bottom_sum + 12'(lo) + 12'(hi);
            if (take && write_col[3:2] == last_x) right_sum <= right_sum + 12'(write_word[31:24]);
            case (state)
                IDLE: if (start_valid) begin
                    read_address <= source_address;
                    load_y <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    result_good <= 0;
                    issue <= 0;
                    retired <= 0;
                    quantized_row <= 0;
                    ir_row <= 0;
                    valid <= 0;
                    emit_y <= 0;
                    emit_x <= 0;
                    coeff_y <= 0;
                    issued_words <= 0;
                    done_words <= 0;
                    done_levels <= 0;
                    state <= REQUEST;
                end
                REQUEST: if (read_ready) state <= RESPONSE;
                RESPONSE: if (response_valid) begin
                    load_y <= load_y + 1'b1;
                    read_address <= read_address + (chroma ? 64'd1024 : 64'd2048);
                    if (response_error) state <= RESULT;
                    else if (load_y == last) state <= chroma ? AVERAGE : COLUMN;
                    else state <= REQUEST;
                end
                AVERAGE: begin
                    issue <= issue + 1'b1;
                    if (issue == 6) state <= EMIT;
                end
                COLUMN: begin
                    if (f_issue) issue <= issue + 1'b1;
                    if (f_out) begin
                        retired <= retired + 1'b1;
                        if (&retired) begin
                            issue <= 0;
                            state <= ROW_PASS;
                        end
                    end
                end
                ROW_PASS: begin
                    if (f_issue) issue <= issue + 1'b1;
                    if (f_out) retired <= retired + 1'b1;
                    if (q_out) quantized_row <= quantized_row + 1'b1;
                    if (i_out) begin
                        ir_row <= ir_row + 1'b1;
                        if (ir_row == 6) begin
                            issue <= 0;
                            retired <= 0;
                            state <= INVERSE;
                        end
                    end
                end
                INVERSE: begin
                    if (i_issue) issue <= issue + 1'b1;
                    if (i_out) begin
                        retired <= retired + 1'b1;
                        if (&retired) state <= EMIT;
                    end
                end
                EMIT: begin
                    if (advance) begin
                        valid <= {valid[1:0],!issued_words};
                        emit_x <= emit_x == last_x ? 0 : emit_x + 1'b1;
                        if (emit_x == last_x) begin
                            emit_y <= emit_y + 1'b1;
                            if (emit_y == last) issued_words <= 1;
                        end
                    end
                    if (take && write_row == last && write_col[3:2] == last_x) done_words <= 1;
                    if (level_valid && level_ready) begin
                        coeff_y <= coeff_y + 1'b1;
                        if (coeff_y == last) done_levels <= 1;
                    end
                    if (done_words && done_levels) state <= COMMIT;
                end
                COMMIT: begin
                    result_good <= 1;
                    state <= RESULT;
                end
                RESULT: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
