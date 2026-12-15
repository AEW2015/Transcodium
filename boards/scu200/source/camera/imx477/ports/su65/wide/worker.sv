`timescale 1ns/1ps
// Single-plane worker with eight independent serial Q80 transform lanes.
// Each pass issues one coordinate across eight consecutive vectors per cycle.
module av1_block_recon_ddr (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [63:0] source_address,
    input logic chroma, inter,
    input logic [7:0] dc_pixel,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic read_valid,
    input logic read_ready,
    output logic [63:0] read_address,
    input logic response_valid, response_error,
    output logic response_ready,
    input logic [127:0] response_source_pixels, response_reference_pixels,
    output logic write_valid,
    input logic write_ready,
    output logic [31:0] write_word,
    output logic [3:0] write_col, write_row,
    output logic level_valid,
    input logic level_ready,
    output logic [287:0] level_values,
    output logic result_valid, result_good,
    input logic result_ready,
    output logic [11:0] bottom_sum, right_sum
);
    typedef enum logic [3:0] {IDLE, REQUEST, RESPONSE, LOAD, APPLY, EMIT, LEVEL, RESULT} state_t;
    state_t state;
    localparam logic [1:0] FWD_COL=0, FWD_ROW=1, INV_ROW=2, INV_COL=3;
    logic [1:0] pass;
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    wire [4:0] final_index = {!chroma,last};
    logic [3:0] load_row;
    logic load_half;
    logic [127:0] src, pred;
    logic [4:0] issue, retire;
    logic issued_all, first_coeff;
    logic [2:0] quant_pipe;
    wire [7:0] dvalid;
    wire feed = state == APPLY && !issued_all;
    wire consume = state == APPLY && (pass == FWD_ROW ? quant_pipe[2] : dvalid[0]);
    wire accepting = write_valid && write_ready;
    wire last_word = write_col[3:2] == last[3:2];
    wire [4:0] emit_coord = {write_col[3],write_row};

    // A 32-slot plane uses {vector_group,sample}. After a transpose the
    // group and sample high bits exchange places. Bank = row[2:0] XOR col[2:0].
    // A complete read burst (32 or 8 clocks) retires before the first result
    // (DCT latency 120 or 72). Thus a single pipelined XOR permutation can
    // serve both reads and writes, with no overlapping memory generations.
    logic [4:0] slot [0:3];
    logic [3:0] from_mem, to_mem;
    always_ff @(posedge clk) begin
        if (reset) begin
            from_mem <= 0;
            to_mem <= 0;
            quant_pipe <= 0;
        end else begin
            from_mem <= {from_mem[2:0],feed};
            to_mem <= {to_mem[2:0],consume};
            quant_pipe <= {quant_pipe[1:0],state == APPLY && pass == FWD_ROW && dvalid[0]};
        end
        slot[0] <= feed ? issue : retire;
        for (int i=1;i<4;i++) slot[i] <= slot[i-1];
    end
    wire finish_pass = to_mem[3] && slot[3] == final_index;
    wire store_dq = consume && pass == FWD_ROW;
    wire store_levels = from_mem[3] && pass == INV_ROW;
    wire [4:0] natural_write = state == LOAD ? {load_half,load_row} :
                               store_levels ? slot[3] : retire;
    wire [4:0] natural_read = state == EMIT ? emit_coord : issue;
    wire [4:0] predictor_index = {load_half,load_row};
    wire direct_input = pass == FWD_COL || pass == INV_ROW;
    logic signed [15:0] route [0:7], permute_lo [0:7], transposed [0:7];
    wire [63:0] eight_pixels;

    function automatic logic signed [15:0] clip16(input logic signed [17:0] v);
        if (v[17:15] != {3{v[15]}}) clip16 = v[17] ? 16'sh8000 : 16'sh7fff;
        else clip16 = v[15:0];
    endfunction

    function automatic [7:0] pixel(input logic signed [17:0] v, input logic [7:0] p);
        logic signed [18:0] y;
        y = ((19'(v)+19'sd8) >>> 4) + $signed({11'd0,p});
        pixel = y[18] ? 8'd0 : |y[17:8] ? 8'd255 : y[7:0];
    endfunction

    for (genvar b=0; b<8; b++) begin : bank
        localparam logic [2:0] LANE = 3'(b);
        (* ram_style="distributed" *) logic signed [15:0] natural [0:31];
        (* ram_style="distributed" *) logic signed [15:0] diagonal [0:31];
        (* ram_style="distributed" *) logic [7:0] predictors [0:31];
        (* ram_style="distributed" *) logic [7:0] reconstructed [0:31];
        logic signed [15:0] direct_q [0:3];
        logic signed [15:0] bank_read, write_data;
        wire [4:0] bank_index = {issue[3],issue[4],LANE ^ issue[2:0]};
        wire [2:0] lo = LANE ^ {1'b0,slot[1][1:0]};
        wire [2:0] hi = LANE ^ {slot[2][2],2'b0};
        wire signed [15:0] din = direct_input ? direct_q[3] : transposed[b];
        wire signed [17:0] dout, level, dequant;
        wire dc = first_coeff && (b == 0);
        su65_dct dct(.clk, .reset, .is16(!chroma), .inverse(pass[1]),
            .cos12(pass == FWD_ROW && !chroma), .in_valid(from_mem[3]),
            .sample_in({{2{din[15]}},din}), .in_ready(),
            .out_valid(dvalid[b]), .sample_out(dout));
        quant_lane quantize(clk, dc, dout, round_dc, round_ac, quant_dc, quant_ac,
                            dequant_dc, dequant_ac, level, dequant);

        wire [7:0] p = pred[b*8+:8];
        wire signed [15:0] difference = $signed({8'd0,src[b*8+:8]}) - $signed({8'd0,p});
        wire signed [18:0] wide = 19'(dout);
        wire signed [17:0] rounded = chroma ? 18'((wide+19'sd1) >>> 1) :
                                              18'((wide+19'sd2) >>> 2);
        // FWD_COL operates on 8-bit pixel differences scaled by four. Its
        // rounded result fits in signed 16 bits. INV_ROW clips before INV_COL.
        wire signed [15:0] transformed = pass == INV_ROW ? clip16(rounded) : rounded[15:0];
        wire signed [15:0] next_natural = state == LOAD ? difference <<< 2 :
                                           store_levels ? transposed[b] : clip16(dequant);
        wire signed [15:0] direct = natural[natural_read];
        wire [17:0] extended = {{2{direct[15]}},direct};
        always_ff @(posedge clk) begin
            if (state == LOAD) predictors[predictor_index] <= p;
            // Residuals -> dequantized levels -> reordered quantized levels.
            // INV_ROW overwrites each dequantized entry only after reading it.
            if (state == LOAD || store_dq || store_levels)
                natural[natural_write] <= next_natural;
            direct_q[0] <= direct;
            for (int j=1;j<4;j++) direct_q[j] <= direct_q[j-1];

            bank_read <= diagonal[bank_index];
            write_data <= pass == FWD_ROW ? level[15:0] : transformed;
            route[b] <= to_mem[0] ? write_data : bank_read;
            permute_lo[b] <= route[lo];
            transposed[b] <= permute_lo[hi];
            if (to_mem[3] && pass != INV_COL)
                diagonal[slot[3]] <= transposed[b];
            if (consume && pass == INV_COL)
                reconstructed[retire] <= pixel(dout,predictors[retire]);

            if (accepting && !write_col[3]) level_values[18*b+:18] <= extended;
            if (accepting && (write_col[3] || chroma))
                level_values[144+18*b+:18] <= chroma ? 18'd0 : extended;
        end
        assign eight_pixels[8*b+:8] = reconstructed[emit_coord];
    end

    assign start_ready = !reset && state == IDLE;
    assign read_valid = !reset && state == REQUEST;
    assign response_ready = !reset && state == RESPONSE;
    assign write_valid = !reset && state == EMIT;
    assign write_word = write_col[2] ? eight_pixels[63:32] : eight_pixels[31:0];
    assign level_valid = !reset && state == LEVEL;
    assign result_valid = !reset && state == RESULT;

    logic [8:0] pair0, pair1;
    logic add_bottom;
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            pass <= FWD_COL;
            add_bottom <= 0;
        end else begin
            // Accumulate only accepted edge pixels. The final row's LEVEL
            // handshake provides the extra cycle to commit the final sum.
            add_bottom <= accepting && write_row == last;
            pair0 <= {1'b0,write_word[7:0]} + {1'b0,write_word[15:8]};
            pair1 <= {1'b0,write_word[23:16]} + {1'b0,write_word[31:24]};
            if (add_bottom) bottom_sum <= bottom_sum + 12'(pair0) + 12'(pair1);
            if (accepting && last_word) right_sum <= right_sum + 12'(write_word[31:24]);
            case (state)
                IDLE: if (start_valid) begin
                    read_address <= source_address;
                    load_row <= 0;
                    load_half <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    result_good <= 0;
                    pass <= FWD_COL;
                    first_coeff <= 1;
                    issue <= 0;
                    retire <= 0;
                    issued_all <= 0;
                    state <= REQUEST;
                end
                REQUEST: if (read_ready) state <= RESPONSE;
                RESPONSE: if (response_valid) begin
                    src <= response_source_pixels;
                    pred <= inter ? response_reference_pixels : {16{dc_pixel}};
                    state <= response_error ? RESULT : LOAD;
                end
                LOAD: begin
                    src[63:0] <= src[127:64];
                    pred[63:0] <= pred[127:64];
                    load_half <= !load_half && !chroma;
                    if (chroma || load_half) begin
                        load_row <= load_row+1'b1;
                        read_address <= read_address + (chroma ? 64'd1024 : 64'd2048);
                        state <= load_row == last ? APPLY : REQUEST;
                    end
                end
                APPLY: begin
                    if (feed) begin
                        if (issue == final_index) issued_all <= 1;
                        issue <= issue + 1'b1;
                    end
                    if (dvalid[0] && pass == FWD_ROW) first_coeff <= 0;
                    if (consume) retire <= retire+1'b1;
                    if (finish_pass) begin
                        pass <= pass + 1'b1;
                        issued_all <= 0;
                        issue <= 0;
                        retire <= 0;
                        if (pass == INV_COL) begin
                            write_row <= 0;
                            write_col <= 0;
                            state <= EMIT;
                        end
                    end
                end
                EMIT: if (accepting) begin
                    write_col <= write_col+4'd4;
                    if (last_word) state <= LEVEL;
                end
                LEVEL: if (level_ready) begin
                    write_col <= 0;
                    write_row <= write_row + 1'b1;
                    if (write_row == last) begin
                        result_good <= 1;
                        state <= RESULT;
                    end else state <= EMIT;
                end
                RESULT: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
