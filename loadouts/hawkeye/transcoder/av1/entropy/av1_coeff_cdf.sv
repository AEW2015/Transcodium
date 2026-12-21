// Tile-local AV1 inverse CDFs for square 16x16 and 32x32 DCT_DCT coefficients.
module av1_coeff_cdf (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic [7:0] tile_base_qindex,
    input  logic tile_enable_update,
    input  logic in_valid,
    output logic in_ready,
    input  logic in_size32, in_chroma,
    input  logic [2:0] in_kind,
    input  logic [4:0] in_context,
    input  logic [3:0] in_value, in_alphabet,
    output logic out_valid,
    input  logic out_ready,
    output logic [15:0] out_icdf_before, out_icdf_after,
    output logic [3:0] out_symbol, out_alphabet,
    output logic tile_error
);
    localparam logic [2:0] EOB_FLAG = 3'd0, EOB_EXTRA = 3'd1, BASE_EOB = 3'd2,
        BASE = 3'd3, BASE_RANGE = 3'd4, DC_SIGN = 3'd5, BYPASS = 3'd6, TXB_SKIP = 3'd7;
    localparam int SMALL_ROWS = 272;

    `include "av1_coeff_cdf_defaults.svh"

    logic active, enable_update, pending, pending_bad, pending_bypass, pending_eob;
    logic pending_dirty, pending_forward;
    logic [1:0] bucket, input_bank;
    logic [8:0] input_row, pending_row, plane_base;
    logic [3:0] input_expected_alphabet;
    logic input_context_valid, input_good, input_fire, output_fire, update_fire, forward_write;
    logic [5:0] count, new_count;
    logic [2:0] rate;

    logic [SMALL_ROWS-1:0] small_dirty;
    logic [3:0] eob_dirty;
    logic [53:0] small_live [0:SMALL_ROWS-1];
    logic [165:0] eob_live [0:3];
    logic [53:0] small_data;
    logic [165:0] eob_data, forward_data, selected, updated;
    logic [47:0] small_seed;
    logic [159:0] eob_seed;

    assign input_bank = {in_size32, in_chroma};
    assign plane_base = 9'(input_bank) * 9'd60;
    always_comb begin
        input_row = 9'd0;
        input_expected_alphabet = 4'd2;
        input_context_valid = 1'b1;
        case (in_kind)
            EOB_FLAG: begin
                input_row = {7'b0, input_bank};
                input_expected_alphabet = in_size32 ? 4'd11 : 4'd9;
                input_context_valid = in_context == 0;
            end
            EOB_EXTRA: begin
                input_row = plane_base + {4'b0, in_context};
                input_context_valid = in_context < (in_size32 ? 5'd9 : 5'd7);
            end
            BASE_EOB: begin
                input_row = plane_base + 9'd9 + {4'b0, in_context};
                input_expected_alphabet = 4'd3;
                input_context_valid = in_context < 4;
            end
            BASE: begin
                input_row = plane_base + 9'd13 + {4'b0, in_context};
                input_expected_alphabet = 4'd4;
                input_context_valid = in_context < 26;
            end
            BASE_RANGE: begin
                input_row = plane_base + 9'd39 + {4'b0, in_context};
                input_expected_alphabet = 4'd4;
                input_context_valid = in_context < 21;
            end
            DC_SIGN: begin
                input_row = (in_chroma ? 9'd269 : 9'd266) + {4'b0, in_context};
                input_context_valid = in_context < 3;
            end
            BYPASS: input_context_valid = in_context == 0;
            TXB_SKIP: begin
                input_row = (in_size32 ? 9'd253 : 9'd240) + {4'b0, in_context};
                input_context_valid = in_context < 13;
            end
        endcase
    end

    assign input_good = input_context_valid && in_alphabet == input_expected_alphabet && in_value < in_alphabet;
    assign tile_init_ready = !rst && !pending;
    assign in_ready = !rst && active && !tile_error && !tile_init_valid && (!pending || output_fire);
    assign input_fire = in_valid && in_ready;
    assign out_valid = !rst && pending && !pending_bad;
    assign output_fire = out_valid && out_ready;
    assign update_fire = output_fire && enable_update && !pending_bypass;
    assign forward_write = update_fire && input_good && in_kind != BYPASS &&
        (in_kind == EOB_FLAG) == pending_eob && input_row == pending_row;

    always_comb begin
        if (pending_forward) selected = forward_data;
        else if (pending_eob) selected = pending_dirty ? eob_data : {6'b0, eob_seed};
        else selected = pending_dirty ? {small_data[53:48], 112'b0, small_data[47:0]} : {118'b0, small_seed};
    end

    assign out_icdf_before = out_symbol == 0 ? 16'd32768 :
        pending_bypass ? 16'd16384 : selected[(out_symbol - 4'd1)*16+:16];
    assign out_icdf_after = out_symbol == out_alphabet - 4'd1 ? 16'd0 :
        pending_bypass ? 16'd16384 : selected[out_symbol*16+:16];

    assign count = selected[165:160];
    assign new_count = count + {5'b0, count < 32};
    assign rate = 3'd4 + {1'b0, count[5:4]} + {2'b0, out_alphabet > 3};
    always_comb begin
        updated = selected;
        updated[165:160] = new_count;
        for (int index = 0; index < 10; index++) begin
            if (4'(index) < out_alphabet - 4'd1) begin
                if (4'(index) < out_symbol) begin
                    updated[index*16+:16] = selected[index*16+:16] +
                        ((16'd32768 - selected[index*16+:16]) >> rate);
                end else begin
                    updated[index*16+:16] = selected[index*16+:16] - (selected[index*16+:16] >> rate);
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (input_fire && input_good && in_kind != BYPASS) begin
            if (in_kind == EOB_FLAG) begin
                eob_seed <= eob_default({bucket, input_bank});
                eob_data <= eob_live[input_bank];
            end else begin
                small_seed <= small_default(11'(bucket) * 11'd272 + 11'(input_row));
                small_data <= small_live[input_row];
            end
            if (forward_write) forward_data <= updated;
        end
        if (update_fire) begin
            if (pending_eob) eob_live[pending_row[1:0]] <= updated;
            else small_live[pending_row] <= {updated[165:160], updated[47:0]};
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 1'b0;
            pending <= 1'b0;
            tile_error <= 1'b0;
        end else if (tile_init_ready && tile_init_valid) begin
            active <= 1'b1;
            enable_update <= tile_enable_update;
            if (tile_base_qindex <= 20) bucket <= 2'd0;
            else if (tile_base_qindex <= 60) bucket <= 2'd1;
            else if (tile_base_qindex <= 120) bucket <= 2'd2;
            else bucket <= 2'd3;
            small_dirty <= '0;
            eob_dirty <= '0;
            tile_error <= 1'b0;
        end else begin
            if (pending && pending_bad) begin
                pending <= 1'b0;
                tile_error <= 1'b1;
            end
            if (output_fire) pending <= 1'b0;
            if (update_fire) begin
                if (pending_eob) eob_dirty[pending_row[1:0]] <= 1'b1;
                else small_dirty[pending_row] <= 1'b1;
            end
            if (input_fire) begin
                pending <= 1'b1;
                pending_bad <= !input_good;
                pending_eob <= in_kind == EOB_FLAG;
                pending_bypass <= in_kind == BYPASS;
                pending_forward <= forward_write;
                pending_row <= input_row;
                if (input_good && in_kind != BYPASS)
                    pending_dirty <= in_kind == EOB_FLAG ? eob_dirty[input_bank] : small_dirty[input_row];
                out_symbol <= in_value;
                out_alphabet <= in_alphabet;
            end
        end
    end
endmodule
