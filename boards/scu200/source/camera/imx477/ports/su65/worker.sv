`timescale 1ns/1ps
// A single packed-row worker handles all planes. Transform order, rounding,
// quantization and saturated reconstruction follow the parallel cam5 worker.
// Addresses are {row[3:0], column[3:0]} even for an 8x8 chroma block.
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
    typedef enum logic [3:0] {IDLE, REQUEST, RESPONSE, LOAD, APPLY,
        READ_WORD, PACK, WRITE_WORD, ALIGN_ROW, LEVEL, RESULT} state_t;
    state_t state;
    logic [1:0] pass;
    localparam logic [1:0] FWD_COL=0, FWD_ROW=1, INV_ROW=2, INV_COL=3;
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    wire [7:0] final_index = {last,last};
    logic [7:0] load_position, issue, retire, emit_index;
    logic [127:0] src, pred;
    logic [3:0] align_count;
    logic [2:0] quant_pipe;
    logic first_coeff, issued_all, input_valid;
    logic signed [17:0] dout, level, dequant, work_read, coeff_read;
    logic din_ready, dout_valid;
    wire feed = state == APPLY && !issued_all && (!input_valid || din_ready);
    wire column_pass = pass == FWD_COL || pass == INV_COL;
    function automatic [7:0] advance(input [7:0] position, input [3:0] limit);
        return position[3:0] == limit ? {position[7:4]+1'b1,4'b0} : position + 1'b1;
    endfunction
    function automatic [7:0] permute(input [7:0] index, input logic transpose);
        return transpose ? {index[3:0],index[7:4]} : index;
    endfunction
    function automatic logic signed [17:0] clip16(input logic signed [17:0] x);
        if (x > 32767) return 18'sd32767;
        if (x < -32768) return -18'sd32768;
        return x;
    endfunction
    function automatic [7:0] pixel(input logic signed [17:0] x, input [7:0] p);
        logic signed [18:0] y;
        y = ((19'(x)+19'sd8) >>> 4) + $signed({11'd0,p});
        return y[18] ? 8'd0 : |y[17:8] ? 8'd255 : y[7:0];
    endfunction

    // Scratch pages ping-pong at pass boundaries. The two axes are selected
    // by exchanging address nibbles, avoiding wide transpose multiplexers.
    (* ram_style="distributed" *) logic signed [17:0] work [0:511];
    (* ram_style="distributed" *) logic signed [17:0] coefficients [0:255];
    (* ram_style="distributed" *) logic [7:0] predictors [0:255];
    wire [7:0] destination = permute(retire,column_pass);
    wire [7:0] pred_pixel = predictors[destination];
    wire signed [17:0] difference = $signed({10'b0,src[7:0]}) - $signed({10'b0,pred[7:0]});
    wire signed [18:0] widened = 19'(dout);
    wire signed [17:0] rounded = chroma ? 18'((widened+19'sd1) >>> 1) :
                                         18'((widened+19'sd2) >>> 2);
    wire [7:0] recon = pixel(dout,pred_pixel);
    wire signed [17:0] store_value = pass == FWD_ROW ? clip16(dequant) :
                                     pass == INV_COL ? $signed({10'b0,recon}) :
                                     pass == INV_ROW ? clip16(rounded) : rounded;
    wire storing = state == APPLY && (pass == FWD_ROW ? quant_pipe[2] : dout_valid);
    wire [8:0] work_read_address = state == APPLY ?
        {pass[0],permute(issue,column_pass)} : {1'b0,emit_index};
    wire [8:0] work_write_address = state == LOAD ?
        {1'b0,load_position} : {!pass[0],destination};
    always_ff @(posedge clk) begin
        if (state == LOAD) predictors[load_position] <= pred[7:0];
        if (state == LOAD || storing)
            work[work_write_address] <= state == LOAD ? difference <<< 2 : store_value;
        if (storing && pass == FWD_ROW) coefficients[destination] <= level;
        if (feed || state == READ_WORD) work_read <= work[work_read_address];
        if (state == READ_WORD) coeff_read <= coefficients[emit_index];
    end

    su65_dct dct(.clk, .reset, .is16(!chroma), .inverse(pass[1]),
        .cos12(pass == FWD_ROW && !chroma), .in_valid(input_valid),
        .sample_in(work_read), .in_ready(din_ready), .out_valid(dout_valid), .sample_out(dout));
    quant_lane quantize(clk, first_coeff, dout, round_dc, round_ac, quant_dc, quant_ac,
                        dequant_dc, dequant_ac, level, dequant);

    assign start_ready = !reset && state == IDLE;
    assign read_valid = !reset && state == REQUEST;
    assign response_ready = !reset && state == RESPONSE;
    assign write_valid = !reset && state == WRITE_WORD;
    assign write_col = {emit_index[3:2],2'b00};
    assign write_row = emit_index[7:4];
    assign level_valid = !reset && state == LEVEL;
    assign result_valid = !reset && state == RESULT;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            pass <= FWD_COL;
            input_valid <= 0;
            quant_pipe <= 0;
        end else begin
            quant_pipe <= {quant_pipe[1:0], state == APPLY && dout_valid && pass == FWD_ROW};
            if (din_ready || !input_valid) input_valid <= feed;
            case (state)
                IDLE: if (start_valid) begin
                    read_address <= source_address;
                    load_position <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    result_good <= 0;
                    pass <= FWD_COL;
                    first_coeff <= 1;
                    issued_all <= 0;
                    issue <= 0;
                    retire <= 0;
                    state <= REQUEST;
                end
                REQUEST: if (read_ready) state <= RESPONSE;
                RESPONSE: if (response_valid) begin
                    src <= response_source_pixels;
                    pred <= inter ? response_reference_pixels : {16{dc_pixel}};
                    state <= response_error ? RESULT : LOAD;
                end
                LOAD: begin
                    src <= src >> 8;
                    pred <= pred >> 8;
                    load_position <= advance(load_position,last);
                    if (load_position == final_index) state <= APPLY;
                    else if (load_position[3:0] == last) begin
                        read_address <= read_address + (chroma ? 64'd1024 : 64'd2048);
                        state <= REQUEST;
                    end
                end
                APPLY: begin
                    if (feed) begin
                        issue <= advance(issue,last);
                        if (issue == final_index) issued_all <= 1;
                    end
                    if (dout_valid && pass == FWD_ROW) first_coeff <= 0;
                    if (storing) begin
                        if (pass == INV_COL) begin
                            if (destination[7:4] == last) bottom_sum <= bottom_sum + 12'(recon);
                            if (destination[3:0] == last) right_sum <= right_sum + 12'(recon);
                        end
                        retire <= advance(retire,last);
                        if (retire == final_index) begin
                            issued_all <= 0;
                            issue <= 0;
                            retire <= 0;
                            pass <= pass + 1'b1;
                            if (pass == INV_COL) begin
                                emit_index <= 0;
                                state <= READ_WORD;
                            end
                        end
                    end
                end
                READ_WORD: state <= PACK;
                PACK: begin
                    write_word <= {work_read[7:0],write_word[31:8]};
                    level_values <= {coeff_read,level_values[287:18]};
                    if (&emit_index[1:0]) state <= WRITE_WORD;
                    else begin
                        emit_index <= emit_index + 1'b1;
                        state <= READ_WORD;
                    end
                end
                WRITE_WORD: if (write_ready) begin
                    if (emit_index[3:0] == last) begin
                        align_count <= 0;
                        state <= chroma ? ALIGN_ROW : LEVEL;
                    end else begin
                        emit_index <= emit_index + 1'b1;
                        state <= READ_WORD;
                    end
                end
                ALIGN_ROW: begin
                    level_values <= {18'b0,level_values[287:18]};
                    align_count <= align_count + 1'b1;
                    if (align_count == 7) state <= LEVEL;
                end
                LEVEL: if (level_ready) begin
                    emit_index <= advance(emit_index,last);
                    if (emit_index == final_index) begin
                        state <= RESULT;
                        result_good <= 1;
                    end else state <= READ_WORD;
                end
                RESULT: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
