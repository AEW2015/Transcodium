`timescale 1ns/1ps

// Restricted 1920x1080 color AV1 with one tile and four 32x32 blocks per superblock.
// Pixel beats are standard viewport NV12. Edge means use visible samples.
// INTER_RESIDUALS enables zero-MV LAST. Sample force_key on the first input beat.
module color_hd_spatial #(
    parameter bit INTER_RESIDUALS = 0,
    parameter bit EXACT_RATE = 0,
    parameter bit ADDRESSED_INPUT = 0
) (
    input  logic clk, reset, pixel_valid,
    output logic pixel_ready,
    input  logic [15:0] pixel_data,
    input  logic force_key,
    input  logic addressed_valid, addressed_end,
    output logic addressed_ready,
    input  logic [1:0] addressed_plane,
    input  logic [10:0] addressed_block,
    input  logic [31:0] addressed_data,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe,
    input  logic [10:0] recon_address,
    output logic [23:0] recon_block,
    output logic error
);
    typedef enum logic [4:0] {
        INPUT, READ_SUM, READ_LEFT, COMPUTE_MEAN, CHECK_REFERENCE, PREDICT,
        QUANTIZE, DEQUANTIZE, IDCT_ROW, IDCT_COLUMN, RECONSTRUCT,
        TILE_START, READ_COEFFICIENTS, READ_COEFF_LEFT, READ_COEFF_ABOVE, SELECT_CONTEXT,
        PARTITION_SPLIT, BLOCK_PREFIX, TX_SKIP, TX_TYPE, EOB_FLAG, COEFF_BASE, BASE_RANGE,
        DC_SIGN, GOLOMB, FINISH, WAIT_TILE, LEAD, SIZE_BYTE, FRAME_HEADER,
        TILE_READ, TILE_OUT
    } state_t;
    state_t state;
    typedef enum logic [1:0] {EMIT, COUNT_INTER, COUNT_KEY} rate_pass_t;
    rate_pass_t rate_pass;
    localparam bit USE_RATE = INTER_RESIDUALS && EXACT_RATE;
    localparam logic [7:0] LEAD_BYTES [0:15] = '{
        8'h12, 8'h00, 8'h0a, 8'h0b, 8'h00, 8'h00, 8'h00, 8'h42,
        8'hab, 8'hbf, 8'hc3, 8'h71, 8'hd6, 8'h00, 8'h20, 8'h32
    };
    localparam logic [7:0] HEADER_BYTES [0:5] = '{
        8'h18, 8'h8d, 8'h00, 8'h00, 8'h00, 8'h80
    };
    localparam logic [7:0] INTER_HEADER [0:11] = '{
        8'h34, 8'hc0, 8'h20, 8'h00, 8'h00, 8'h42,
        8'h34, 8'h00, 8'h00, 8'h02, 8'h00, 8'h00
    };
    localparam logic [39:0] BLOCK_PREFIX_WORDS [0:3] = '{
        40'h800037e209, 40'h8000044901, 40'h8000431c0c, 40'h800057590d
    };

    localparam int COLUMNS = 60;
    localparam int BLOCKS = 2040;
    localparam logic [5:0] LAST_COLUMN = 6'(COLUMNS-1);
    localparam logic [10:0] LAST_BLOCK = 11'(BLOCKS-1);
    logic [3:0] beat_in_block;
    logic [5:0] input_column;
    logic [4:0] input_block_row;
    logic [10:0] input_line;
    logic [10:0] input_row_base;
    logic input_uv;
    logic have_reference, force_requested, scanning_reference, use_keyframe;
    wire [10:0] input_block = input_row_base + {5'd0,input_column};

    // One read and at most one write per bank, per beat. The capture side
    // accumulates a 16-beat horizontal segment in registers, then combines
    // it with the prior rows' sum for that same superblock. First rows of
    // the superblock bypass the previous sum, so the memories need no reset.
    (* ram_style = "block" *) logic [19:0] y_sum [0:BLOCKS-1];
    (* ram_style = "block" *) logic [19:0] u_sum [0:BLOCKS-1];
    (* ram_style = "block" *) logic [19:0] v_sum [0:BLOCKS-1];
    logic [19:0] cached_y, cached_u, cached_v;
    logic [13:0] segment_y;
    logic [12:0] segment_u, segment_v;

    // The single read port accesses the intra neighbors or the old LAST.
    // A second bank preserves LAST while both rate candidates are evaluated.
    localparam int COLOR_AW = USE_RATE ? 12 : 11;
    localparam int COLOR_ENTRIES = USE_RATE ? 2048+BLOCKS : BLOCKS;
    (* ram_style = "block" *) logic [23:0] colors [0:COLOR_ENTRIES-1];
    logic reference_bank;
    wire trial_bank = USE_RATE && !reference_bank;
    (* ram_style = "block" *) logic [35:0] coefficients [0:BLOCKS-1];
    logic [23:0] cached_colors, above_colors;
    logic [7:0] next_y, next_u;
    logic [35:0] cached_coefficients, block_coefficients;
    logic [5:0] left_context, above_context;
    logic [11:0] next_y_coeff, next_u_coeff, current_coeff;
    logic current_negative;
    logic [10:0] block_id;
    logic [5:0] column, block_row;
    logic [1:0] plane;
    logic [7:0] predictor, mean_sample, difference;

    wire [7:0] sample0 = pixel_data[7:0];
    wire [7:0] sample1 = pixel_data[15:8];
    wire [13:0] row_y = segment_y + {6'd0,sample0} + {6'd0,sample1};
    wire [12:0] row_u = segment_u + {5'd0,sample0};
    wire [12:0] row_v = segment_v + {5'd0,sample1};
    wire addressed_commit;
    if (ADDRESSED_INPUT) begin : addressed
        logic clearing, previous_valid, pending;
        logic [10:0] clear_block, next_block, previous_block;
        logic [1:0] next_plane, previous_plane;
        logic [9:0] next_sum;
        logic [19:0] previous_sum;
        wire [10:0] address = state == INPUT ? addressed_block : block_id;
        wire [19:0] cached = next_plane == 0 ? cached_y : next_plane == 1 ? cached_u : cached_v;
        wire forward = previous_valid && next_block == previous_block && next_plane == previous_plane;
        wire [19:0] total = (forward ? previous_sum : cached) + 20'(next_sum);
        wire [7:0] a = addressed_data[7:0], b = addressed_data[15:8];
        wire [7:0] c = addressed_data[23:16], d = addressed_data[31:24];

        assign addressed_ready = state == INPUT && !reset && !clearing;
        assign addressed_commit = addressed_ready && addressed_end && !pending;
        always_ff @(posedge clk) begin
            cached_y <= y_sum[address];
            cached_u <= u_sum[address];
            cached_v <= v_sum[address];
            if (!reset && clearing) begin
                y_sum[clear_block] <= 0;
                u_sum[clear_block] <= 0;
                v_sum[clear_block] <= 0;
            end else if (!reset && pending) begin
                if (next_plane == 0) y_sum[next_block] <= total;
                if (next_plane == 1) u_sum[next_block] <= total;
                if (next_plane == 2) v_sum[next_block] <= total;
            end
        end
        always_ff @(posedge clk) begin
            if (reset || (byte_valid && byte_ready && byte_last)) begin
                clearing <= 1;
                clear_block <= 0;
                pending <= 0;
                previous_valid <= 0;
            end else begin
                if (clearing) begin
                    if (clear_block == LAST_BLOCK) clearing <= 0;
                    else clear_block <= clear_block + 1'b1;
                end
                pending <= addressed_ready && addressed_valid;
                if (addressed_ready && addressed_valid) begin
                    next_block <= addressed_block;
                    next_plane <= addressed_plane;
                    next_sum <= 10'(a) + 10'(b) + 10'(c) + 10'(d);
                end
                previous_valid <= pending;
                if (pending) begin
                    previous_block <= next_block;
                    previous_plane <= next_plane;
                    previous_sum <= total;
                end
            end
        end
    end else begin : raster
        wire [10:0] sum_address = state == INPUT ? input_block : block_id;
        assign addressed_ready = 0;
        assign addressed_commit = 0;
        always_ff @(posedge clk) begin
            cached_y <= y_sum[sum_address];
            cached_u <= u_sum[sum_address];
            cached_v <= v_sum[sum_address];
            if (state == INPUT && pixel_valid && beat_in_block == 15) begin
                if (input_uv) begin
                    u_sum[input_block] <= (input_block_row == 0 ? 20'd0 : cached_u) + {7'd0,row_u};
                    v_sum[input_block] <= (input_block_row == 0 ? 20'd0 : cached_v) + {7'd0,row_v};
                end else y_sum[input_block] <= (input_block_row == 0 ? 20'd0 : cached_y) + {6'd0,row_y};
            end
        end
    end

    wire chroma = plane != 0;
    wire has_left = column != 0;
    wire has_above = block_row != 0;
    wire clipped_bottom = block_row == 33;
    wire [10:0] above_block = has_above ? block_id - 11'd60 : 11'd0;
    wire [10:0] left_block = has_left ? block_id - 11'd1 : 11'd0;
    wire [10:0] color_address = state == INPUT ? recon_address :
                                scanning_reference || !keyframe ? block_id :
                                state == READ_SUM ? above_block : left_block;
    wire color_read_bank = state == INPUT || scanning_reference || !keyframe ?
                           reference_bank : trial_bank;
    wire [COLOR_AW-1:0] color_read_address = COLOR_AW'({color_read_bank,color_address});
    wire [COLOR_AW-1:0] color_write_address = COLOR_AW'({trial_bank,block_id});
    wire [10:0] coeff_address = state == READ_COEFF_LEFT ? left_block :
                                state == READ_COEFF_ABOVE ? above_block : block_id;
    wire [7:0] above_color = above_colors[plane*8 +: 8];
    wire [7:0] left_color = cached_colors[plane*8 +: 8];
    wire [8:0] neighbors = {1'b0,left_color} + {1'b0,above_color} + 9'd1;
    wire [7:0] dc_predictor = has_left && has_above ? neighbors[8:1] :
                             has_left ? left_color : has_above ? above_color : 8'd128;
    wire [7:0] absolute_residual = mean_sample < predictor ? predictor - mean_sample :
                                    mean_sample - predictor;
    wire [19:0] block_sum = plane == 0 ? cached_y : plane == 1 ? cached_u : cached_v;
    // The final block row has 24 visible Y lines and 12 visible UV
    // lines. Round before shifting out the power of two in each area,
    // then divide the remaining 0..766 numerator by three exactly.
    wire [19:0] rounded_sum = block_sum + (clipped_bottom ? (chroma ? 20'd96 : 20'd384) :
                                                            (chroma ? 20'd128 : 20'd512));
    wire [9:0] numerator = chroma ? rounded_sum[15:6] : rounded_sum[17:8];
    wire [19:0] third = numerator * 10'd683;
    wire [7:0] mean = clipped_bottom ? third[18:11] :
                      chroma ? rounded_sum[15:8] : rounded_sum[17:10];

    // Exact rounded 256*d/99 (Y) and 128*d/99 (UV) for d in 0..255.
    wire [15:0] quant_factor = chroma ? 16'd21183 : 16'd42367;
    wire [23:0] quant_product = difference * quant_factor + 24'd8192;
    wire [11:0] coded_coeff = block_coefficients[plane*12 +: 12];
    wire [10:0] level = coded_coeff[10:0];
    wire [17:0] quant_scaled = current_coeff[10:0] * 7'd99;
    wire [15:0] dequantized = 16'(quant_scaled >> (chroma ? 0 : 1));
    logic signed [17:0] inv_stage;
    wire signed [30:0] cosine_product = inv_stage * 13'sd2896;
    wire signed [17:0] cosine_round = 18'((cosine_product + 31'sd2048) >>> 12);
    wire signed [17:0] reconstructed_value = $signed({10'd0,predictor}) + ((cosine_round + 18'sd8) >>> 4);

    wire [7:0] clipped_sample = inv_stage < 0 ? 8'd0 : inv_stage > 255 ? 8'd255 : inv_stage[7:0];
    assign recon_block = cached_colors;

    always_ff @(posedge clk) begin
        cached_colors <= colors[color_read_address];
        cached_coefficients <= coefficients[coeff_address];
        if (state == RECONSTRUCT && plane == 2) begin
            colors[color_write_address] <= {clipped_sample,next_u,next_y};
            coefficients[block_id] <= {current_coeff,next_u_coeff,next_y_coeff};
        end
    end

    function automatic logic [1:0] entropy_context(input logic [11:0] coefficient);
        return {coefficient[11],coefficient[10:0] != 0};
    endfunction

    wire [5:0] current_context = {entropy_context(cached_coefficients[35:24]),
                                  entropy_context(cached_coefficients[23:12]),
                                  entropy_context(cached_coefficients[11:0])};
    wire [1:0] left_coeff_context = left_context[plane*2 +: 2];
    wire [1:0] above_coeff_context = above_context[plane*2 +: 2];
    wire left_nonzero = has_left && left_coeff_context[0];
    wire above_nonzero = has_above && above_coeff_context[0];
    wire [1:0] neighbors_nonzero = {1'b0,left_nonzero} + {1'b0,above_nonzero};
    wire left_negative = left_nonzero && left_coeff_context[1];
    wire above_negative = above_nonzero && above_coeff_context[1];
    wire [7:0] neighbors_negative = (left_negative ? (clipped_bottom ? 8'd24 : 8'd32) : 8'd0)
                                   + (above_negative ? 8'd32 : 8'd0);
    wire [7:0] neighbors_positive = (left_nonzero && !left_negative ?
                                      (clipped_bottom ? 8'd24 : 8'd32) : 8'd0)
                                   + (above_nonzero && !above_negative ? 8'd32 : 8'd0);
    wire [15:0] skip_cutoff = !chroma ? 16'h0833 : neighbors_nonzero == 0 ? 16'h71c0 :
                              neighbors_nonzero == 1 ? 16'h42b6 : 16'h1741;
    wire [15:0] sign_cutoff = neighbors_negative == neighbors_positive ? (chroma ? 16'h4480 : 16'h4180) :
                              neighbors_negative > neighbors_positive ? (chroma ? 16'h4d80 : 16'h4d00) :
                              (chroma ? 16'h3c80 : 16'h3680);

    logic [1:0] range_step;
    logic [3:0] header_index, tail_pos, tail_zeros;
    logic [10:0] tail;
    wire [10:0] golomb_value = level - 11'd14;
    wire [10:0] base_offset = level - 11'd3 - 11'(range_step * 2'd3);
    wire [1:0] base_symbol = base_offset > 3 ? 2'd3 : base_offset[1:0];
    wire [15:0] br1 = chroma ? 16'h4aff : 16'h5cb0;
    wire [15:0] br2 = chroma ? 16'h32a8 : 16'h463e;
    wire [15:0] br3 = chroma ? 16'h255a : 16'h3848;

    function automatic logic [3:0] max_bit(input logic [10:0] value);
        max_bit = 0;
        for (int i = 1; i < 11; i++)
            if (value[i]) max_bit = 4'(i);
    endfunction

    function automatic logic [39:0] symbol_bit(input logic value, input logic [15:0] cutoff);
        return {value ? cutoff : 16'h8000, value ? 16'h0000 : cutoff, 3'd0, value, 4'd1};
    endfunction

    function automatic logic [39:0] inter_prefix(input logic [3:0] pos,
                                                input logic [1:0] neighbor_count);
        logic first_block, two_neighbors;
        first_block = neighbor_count == 0;
        two_neighbors = neighbor_count == 2;
        case (pos)
            0: return BLOCK_PREFIX_WORDS[0];
            1: return BLOCK_PREFIX_WORDS[1];
            2: return symbol_bit(1, 16'h7cda);
            3: return symbol_bit(0, first_block ? 16'h3db3 : 16'h0bd0);
            4: return symbol_bit(0, first_block ? 16'h3341 : 16'h0626);
            5: return symbol_bit(0, first_block ? 16'h1f3b : 16'h0369);
            6: return symbol_bit(1, first_block ? 16'h221d : two_neighbors ? 16'h6dbc : 16'h5f3e);
            7: return symbol_bit(1, 16'h7781);
            8: return symbol_bit(0, first_block ? 16'h225a : two_neighbors ? 16'h322d : 16'h1032);
            default: return symbol_bit(0, 16'h09e3);
        endcase
    endfunction

    logic [39:0] command;
    logic [14:0] tile_address;
    wire [15:0] tile_size;
    wire [7:0] tile_data;
    wire tile_ready, tile_done, tile_error;
    wire write_ready, write_done, write_error;
    wire count_ready, count_done, count_error;
    wire [15:0] count_size;
    wire counting = USE_RATE && rate_pass != EMIT;
    logic [16:0] inter_packet_size;
    logic [16:0] payload_length;
    wire [16:0] payload_size = {1'b0,tile_size} + (keyframe ? 17'd6 : 17'd12);
    wire [16:0] count_payload = {1'b0,count_size} + (keyframe ? 17'd6 : 17'd12);
    wire [16:0] count_leb_bytes = count_payload >= 16384 ? 17'd3 :
                                  count_payload >= 128 ? 17'd2 : 17'd1;
    wire [16:0] count_packet_size = count_payload + count_leb_bytes + (keyframe ? 17'd16 : 17'd3);
    always_comb begin
        case (state)
            PARTITION_SPLIT: case ({has_above,has_left})
                2'b00: command = 40'h25da0c8239;
                2'b01: command = 40'h5f640ff539;
                2'b10: command = 40'h5ae712d839;
                default: command = 40'h7a31062239;
            endcase
            BLOCK_PREFIX: command = keyframe ? BLOCK_PREFIX_WORDS[header_index[1:0]] :
                                               inter_prefix(header_index, {1'b0,has_above} + {1'b0,has_left});
            TX_SKIP: command = symbol_bit(level == 0, skip_cutoff);
            TX_TYPE: command = symbol_bit(1, 16'h7d14);
            EOB_FLAG: command = {16'h8000, chroma ? 16'h5306 : 16'h7520, chroma ? 8'h08 : 8'h0a};
            COEFF_BASE: command = {chroma ? 16'h0962 : 16'h349b, 16'h0000, 8'h22};
            BASE_RANGE: case (base_symbol)
                2'd0: command = {16'h8000, br1, 8'h03};
                2'd1: command = {br1, br2, 8'h13};
                2'd2: command = {br2, br3, 8'h23};
                default: command = {br3, 16'h0000, 8'h33};
            endcase
            DC_SIGN: command = symbol_bit(coded_coeff[11], sign_cutoff);
            default: command = symbol_bit(tail_zeros == 0 && tail[tail_pos], 16'h4000);
        endcase
    end
    wire submit = state == PARTITION_SPLIT || state == BLOCK_PREFIX || state == TX_SKIP || state == TX_TYPE || state == EOB_FLAG ||
                  state == COEFF_BASE || state == BASE_RANGE || state == DC_SIGN || state == GOLOMB;
    // The software oracle bounds tile size for key and eligible inter DC levels.
    tile_bytes #(.AW(15)) writer (
        .clk, .reset, .start(!counting && state == TILE_START),
        .submit(submit && !counting), .finish(!counting && state == FINISH),
        .fl(command[39:24]), .fh(command[23:8]), .symbol(command[7:4]), .max_symbol(command[3:0]),
        .ready(write_ready), .done(write_done), .error(write_error), .read_address(tile_address),
        .read_data(tile_data), .size(tile_size)
    );
    if (USE_RATE) begin : rate_counter
        tile_size_counter #(.AW(15)) counter (
            .clk, .reset, .start(counting && state == TILE_START),
            .submit(submit && counting), .finish(counting && state == FINISH),
            .fl(command[39:24]), .fh(command[23:8]), .symbol(command[7:4]), .max_symbol(command[3:0]),
            .ready(count_ready), .done(count_done), .error(count_error), .size(count_size)
        );
    end else begin : no_rate_counter
        assign {count_ready,count_done,count_error,count_size} = '0;
    end
    assign tile_ready = counting ? count_ready : write_ready;
    assign tile_done = counting ? count_done : write_done;
    assign tile_error = counting ? count_error : write_error;
    assign pixel_ready = !ADDRESSED_INPUT && state == INPUT && !reset;
    assign error = tile_error;
    assign keyframe = !INTER_RESIDUALS || use_keyframe;
    assign byte_last = byte_valid && state == TILE_OUT && {1'b0,tile_address} == tile_size - 1'b1;
    always_comb begin
        byte_valid = !reset;
        case (state)
            LEAD: begin
                if (keyframe) byte_data = LEAD_BYTES[header_index];
                else case (header_index)
                    0: byte_data = 8'h12;
                    1: byte_data = 8'h00;
                    default: byte_data = 8'h32;
                endcase
            end
            SIZE_BYTE: byte_data = {|payload_length[16:7],payload_length[6:0]};
            FRAME_HEADER: byte_data = keyframe ? HEADER_BYTES[header_index[2:0]] : INTER_HEADER[header_index];
            TILE_OUT: byte_data = tile_data;
            default: begin
                byte_valid = 0;
                byte_data = 0;
            end
        endcase
    end

    // Visit TL, TR, BL, BR within each 64x64 superblock, advancing
    // to the next row pair after the rightmost superblock.
    task automatic next_block;
        if (!column[0]) begin
            block_id <= block_id + 1'b1;
            column <= column + 1'b1;
        end else if (!block_row[0]) begin
            block_id <= block_id + 11'd59;
            column <= column - 1'b1;
            block_row <= block_row + 1'b1;
        end else if (column != LAST_COLUMN) begin
            block_id <= block_id - 11'd59;
            column <= column + 1'b1;
            block_row <= block_row - 1'b1;
        end else begin
            block_id <= block_id + 1'b1;
            column <= 0;
            block_row <= block_row + 1'b1;
        end
    endtask

    task automatic next_coefficient;
        if (plane != 2) begin
            plane <= plane + 1'b1;
            state <= TX_SKIP;
        end else begin
            if (block_id != LAST_BLOCK) begin
                next_block();
                plane <= 0;
                header_index <= 0;
                state <= READ_COEFFICIENTS;
            end else state <= FINISH;
        end
    endtask

    task automatic start_blocks;
        block_id <= 0;
        column <= 0;
        block_row <= 0;
        plane <= 0;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= INPUT;
            beat_in_block <= 0;
            input_column <= 0;
            input_block_row <= 0;
            input_line <= 0;
            input_row_base <= 0;
            input_uv <= 0;
            segment_y <= 0;
            segment_u <= 0;
            segment_v <= 0;
            use_keyframe <= 1;
            have_reference <= 0;
            force_requested <= 0;
            scanning_reference <= 0;
            rate_pass <= EMIT;
            reference_bank <= 0;
        end else case (state)
            INPUT: if (addressed_commit) begin
                start_blocks();
                use_keyframe <= 1;
                scanning_reference <= INTER_RESIDUALS && have_reference && !force_key;
                state <= READ_SUM;
            end else if (!ADDRESSED_INPUT && pixel_valid) begin
                if (INTER_RESIDUALS && !input_uv && input_line == 0 &&
                    input_column == 0 && beat_in_block == 0)
                    force_requested <= force_key;
                if (beat_in_block != 15) begin
                    beat_in_block <= beat_in_block + 1'b1;
                    if (input_uv) begin
                        segment_u <= row_u;
                        segment_v <= row_v;
                    end else segment_y <= row_y;
                end else begin
                    beat_in_block <= 0;
                    segment_y <= 0;
                    segment_u <= 0;
                    segment_v <= 0;
                    if (input_column != LAST_COLUMN) input_column <= input_column + 1'b1;
                    else begin
                        input_column <= 0;
                        if (input_line == (input_uv ? 539 : 1079)) begin
                            input_line <= 0;
                            input_block_row <= 0;
                            input_row_base <= 0;
                            input_uv <= !input_uv;
                            if (input_uv) begin
                                start_blocks();
                                use_keyframe <= 1;
                                scanning_reference <= INTER_RESIDUALS && have_reference && !force_requested;
                                state <= READ_SUM;
                            end
                        end else begin
                            input_line <= input_line + 1'b1;
                            if (input_block_row == (input_uv ? 15 : 31)) begin
                                input_block_row <= 0;
                                input_row_base <= input_row_base + 11'd60;
                            end else input_block_row <= input_block_row + 1'b1;
                        end
                    end
                end
            end
            READ_SUM: state <= READ_LEFT;
            READ_LEFT: begin
                above_colors <= cached_colors;
                state <= COMPUTE_MEAN;
            end
            COMPUTE_MEAN: begin
                mean_sample <= mean;
                predictor <= scanning_reference || !keyframe ? left_color : dc_predictor;
                state <= scanning_reference ? CHECK_REFERENCE : PREDICT;
            end
            CHECK_REFERENCE: begin
                if (absolute_residual > 32 || (block_id == LAST_BLOCK && plane == 2)) begin
                    use_keyframe <= absolute_residual > 32;
                    scanning_reference <= 0;
                    if (USE_RATE && absolute_residual <= 32) rate_pass <= COUNT_INTER;
                    start_blocks();
                    state <= READ_SUM;
                end else if (plane != 2) begin
                    plane <= plane + 1'b1;
                    state <= COMPUTE_MEAN;
                end else begin
                    next_block();
                    plane <= 0;
                    state <= READ_SUM;
                end
            end
            PREDICT: begin
                difference <= absolute_residual;
                current_negative <= mean_sample < predictor;
                state <= QUANTIZE;
            end
            QUANTIZE: begin
                current_coeff <= {current_negative, difference == 0 ? 11'd0 :
                                  {1'b0,quant_product[23:14]} < 3 ? 11'd3 : {1'b0,quant_product[23:14]}};
                state <= DEQUANTIZE;
            end
            DEQUANTIZE: begin
                inv_stage <= current_coeff[11] ? -$signed({2'd0,dequantized}) :
                                                     $signed({2'd0,dequantized});
                state <= IDCT_ROW;
            end
            IDCT_ROW: begin
                inv_stage <= (cosine_round + 18'sd2) >>> 2;
                state <= IDCT_COLUMN;
            end
            IDCT_COLUMN: begin
                inv_stage <= reconstructed_value;
                state <= RECONSTRUCT;
            end
            RECONSTRUCT: begin
                if (plane == 0) begin
                    next_y <= clipped_sample;
                    next_y_coeff <= current_coeff;
                end else if (plane == 1) begin
                    next_u <= clipped_sample;
                    next_u_coeff <= current_coeff;
                end
                if (plane != 2) begin
                    plane <= plane + 1'b1;
                    state <= COMPUTE_MEAN;
                end else if (block_id != LAST_BLOCK) begin
                    next_block();
                    plane <= 0;
                    state <= READ_SUM;
                end else state <= TILE_START;
            end
            TILE_START: begin
                if (!counting) begin
                    have_reference <= 1;
                    reference_bank <= trial_bank;
                end
                start_blocks();
                header_index <= 0;
                state <= READ_COEFFICIENTS;
            end
            READ_COEFFICIENTS: state <= READ_COEFF_LEFT;
            READ_COEFF_LEFT: begin
                block_coefficients <= cached_coefficients;
                state <= READ_COEFF_ABOVE;
            end
            READ_COEFF_ABOVE: begin
                left_context <= current_context;
                state <= SELECT_CONTEXT;
            end
            SELECT_CONTEXT: begin
                above_context <= current_context;
                state <= !block_row[0] && !column[0] ? PARTITION_SPLIT : BLOCK_PREFIX;
            end
            PARTITION_SPLIT: if (tile_ready) state <= BLOCK_PREFIX;
            BLOCK_PREFIX: if (tile_ready) begin
                header_index <= header_index + 1'b1;
                if (header_index == (keyframe ? 3 : 9)) state <= TX_SKIP;
            end
            TX_SKIP: if (tile_ready) begin
                if (level == 0) next_coefficient();
                else state <= !keyframe && !chroma ? TX_TYPE : EOB_FLAG;
            end
            TX_TYPE: if (tile_ready) state <= EOB_FLAG;
            EOB_FLAG: if (tile_ready) state <= COEFF_BASE;
            COEFF_BASE: if (tile_ready) begin
                range_step <= 0;
                state <= BASE_RANGE;
            end
            BASE_RANGE: if (tile_ready) begin
                range_step <= range_step + 1'b1;
                if (base_symbol != 3 || range_step == 3) state <= DC_SIGN;
            end
            DC_SIGN: if (tile_ready) begin
                if (level < 15) next_coefficient();
                else begin
                    tail <= golomb_value;
                    tail_pos <= max_bit(golomb_value);
                    tail_zeros <= max_bit(golomb_value);
                    state <= GOLOMB;
                end
            end
            GOLOMB: if (tile_ready) begin
                if (tail_zeros != 0) tail_zeros <= tail_zeros - 1'b1;
                else if (tail_pos == 0) next_coefficient();
                else tail_pos <= tail_pos - 1'b1;
            end
            FINISH: if (tile_ready) state <= WAIT_TILE;
            WAIT_TILE: if (tile_done && !error) begin
                if (USE_RATE && rate_pass == COUNT_INTER) begin
                    inter_packet_size <= count_packet_size;
                    use_keyframe <= 1;
                    rate_pass <= COUNT_KEY;
                    start_blocks();
                    state <= READ_SUM;
                end else if (USE_RATE && rate_pass == COUNT_KEY) begin
                    rate_pass <= EMIT;
                    if (inter_packet_size < count_packet_size) begin
                        // The key trial occupied the scratch bank. Recreate
                        // the winning inter coefficients from unchanged LAST.
                        use_keyframe <= 0;
                        start_blocks();
                        state <= READ_SUM;
                    end else state <= TILE_START;
                end else begin
                    header_index <= 0;
                    payload_length <= payload_size;
                    state <= LEAD;
                end
            end
            LEAD: if (byte_ready) begin
                header_index <= header_index + 1'b1;
                if (header_index == (keyframe ? 15 : 2)) state <= SIZE_BYTE;
            end
            SIZE_BYTE: if (byte_ready) begin
                payload_length <= payload_length >> 7;
                if (payload_length < 128) begin
                    header_index <= 0;
                    state <= FRAME_HEADER;
                end
            end
            FRAME_HEADER: if (byte_ready) begin
                header_index <= header_index + 1'b1;
                if (header_index == (keyframe ? 5 : 11)) begin
                    tile_address <= 0;
                    state <= TILE_READ;
                end
            end
            TILE_READ: state <= TILE_OUT;
            TILE_OUT: if (byte_ready) begin
                tile_address <= tile_address + 1'b1;
                state <= byte_last ? INPUT : TILE_READ;
            end
            default: state <= INPUT;
        endcase
    end
endmodule
