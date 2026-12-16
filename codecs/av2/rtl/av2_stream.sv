`timescale 1ns/1ps
// J31 planar input. A successful output is one terminated AV2 tile. The
// processor supplies uncompressed headers from the key flag and tile length.
module av2_stream #(parameter int DEADZONE = 2, parameter bit AC = 0, MOTION = 0, BURST = 0,
                    DETAIL = 0, ADAPTIVE = 0) (
    input logic clk, reset, pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic source_valid, source_good,
    output logic source_ready,
    output logic byte_valid, byte_first, byte_last, byte_abort, byte_key,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    logic discard, sent;
    wire terminal = byte_valid && byte_ready && byte_last;
    wire clear = reset || terminal;
    wire flush = clear || discard;
    assign source_ready = !reset && terminal;

    wire room, invalid, complete, block_valid, block_ready;
    wire [23:0] means;
    assign pixel_ready = !reset && !source_valid && (discard || room);
    wire [279:0] yac;
    wire levels_valid, levels_ready, changed;
    wire [32:0] levels;
    logic inter_pressure, light_pair;
    wire thin_key, tight_inter, merged;
    wire pressure = inter_pressure || tight_inter;
    wire recover_detail = BURST && light_pair && !pressure && !byte_key;
    wire promote;
    if (DETAIL) begin : detect
        av2_luma_step step (
            .clk, .clear(flush), .accept(pixel_valid && pixel_ready && pixel_plane == 0),
            .x(pixel_x), .y(pixel_y), .sample(pixel_data[7:0]), .promote
        );
    end else assign promote = 0;

    if (AC) begin : quality
        wire [15:0] ysum;
        wire [279:0] ac;
        av2_ac_strips #(.N(36)) strips (
            .clk, .reset(flush), .pixel_valid(pixel_valid && !discard && !source_valid),
            .pixel_ready(room), .pixel_x, .pixel_y, .pixel_plane, .pixel_data,
            .invalid, .complete, .block_valid, .block_ready, .means, .ysum, .ac
        );
        av2_ac_predict #(.DEADZONE(DEADZONE), .MOTION(MOTION), .PRUNE_KEYS(DETAIL)) worker (
            .clk, .reset(flush), .key(byte_key), .block_valid, .block_ready, .means,
            .ysum, .ac, .pressure, .thin_key, .recover_detail,
            .levels_valid, .levels_ready, .levels, .yac, .changed
        );
    end else begin : coarse
        assign yac = 0;
        av2_means strips (
            .clk, .reset(flush), .pixel_valid(pixel_valid && !discard && !source_valid),
            .pixel_ready(room), .pixel_x, .pixel_y, .pixel_plane, .pixel_data,
            .invalid, .complete, .block_valid, .block_ready, .means
        );

        av2_predict #(.DEADZONE(DEADZONE)) worker (
            .clk, .reset(flush), .key(byte_key), .block_valid, .block_ready, .means,
            .levels_valid, .levels_ready, .levels, .changed
        );
    end

    wire tile_valid, tile_last, tile_error, tile_ready;
    wire [7:0] tile_data;
    wire syn_valid, syn_ready, merge_sb;
    wire [32:0] syn_levels;
    wire [279:0] syn_ac;
    if (BURST) begin : grouped
        av2_superblock #(.EARLY(DETAIL)) queue (
            .clk, .reset(flush), .key(byte_key),
            .in_valid(levels_valid), .in_ready(levels_ready), .in_data({yac,levels}),
            .out_valid(syn_valid), .out_ready(syn_ready), .out_data({syn_ac,syn_levels}),
            .merge_sb
        );
    end else begin : direct
        assign {syn_ac,syn_levels,syn_valid,levels_ready,merge_sb} =
               {yac,levels,levels_valid,syn_ready,1'b0};
    end
    wire [18:0] frozen_length;
    av2_syntax #(.AC(AC), .MOTION(MOTION), .BURST(BURST), .ADAPTIVE(ADAPTIVE)) syntax (
        .clk, .reset(flush), .key(byte_key), .levels_valid(syn_valid),
        .levels_ready(syn_ready), .levels(syn_levels), .yac(syn_ac), .merge_sb, .merged,
        .tile_valid, .tile_ready, .tile_data, .tile_last, .tile_error, .frozen_length
    );

    // A pending transfer survives a late fault. Only retire the final byte
    // after the source verdict. An abort beat never contributes a tile byte.
    logic [18:0] bytes;
    // Bound native payload even on pathological input. This leaves room
    // for the held beat and all headers below level 5.1 High at 30 fps.
    wire too_large = AC && bytes >= 19'd389998;
    wire failed = discard || invalid || tile_error || too_large || (source_valid && (!source_good || !complete));
    wire room_out = !byte_valid || byte_ready;
    assign tile_ready = room_out && !failed && (!tile_last || source_valid);
    always_ff @(posedge clk) begin
        if (clear) begin
            discard <= 0;
            sent <= 0;
            byte_valid <= 0;
            byte_abort <= 0;
            byte_last <= 0;
            byte_first <= 0;
        end else begin
            if (failed) discard <= 1;
            if (room_out) begin
                byte_valid <= failed ? source_valid : tile_valid && tile_ready;
                byte_abort <= failed;
                byte_data <= failed ? 8'd0 : tile_data;
                byte_first <= !sent;
                byte_last <= failed || tile_last;
                if (!failed && tile_valid && tile_ready) sent <= 1;
            end
        end
    end

    // The original detail tile length drives all feedback, including the
    // 29-picture budget. The transport bound above uses actual bytes.
    wire [18:0] size_actual = ADAPTIVE ? frozen_length : bytes + 1'b1;
    logic [11:0] saved;
    if (BURST) begin : rolling
        av2_budget budget (
            .clk, .reset(reset || (terminal && byte_abort)), .commit(terminal),
            .length(size_actual), .thin_key, .tight_inter
        );
        always_ff @(posedge clk) begin
            if (flush) saved <= 0;
            else if (merged) saved <= saved + 12'd5;
        end
    end else begin : no_budget
        assign saved = 0;
        assign thin_key = 0;
        assign tight_inter = 0;
    end
    localparam logic [23:0] REFRESH_BYTES = MOTION ? 22528 : 32768;
    logic [23:0] key_cost;
    logic [8:0] moving;
    logic [6:0] age;
    logic stable;
    wire [23:0] size = 24'(size_actual) + 24'(saved);
    // At age 3 the current picture is the fourth inter. The previous
    // inter's local pressure and the pre-commit rolling history are both
    // valid here. key_cost is 11 times the key's actual tile size.
    wire expensive = MOTION && size >= 17408;
    logic [18:0] previous_inter;
    wire refresh_light = DETAIL && age >= 3 && inter_pressure && expensive &&
                         size > 24'(previous_inter) && key_cost < 24'd450560 && !thin_key;
    wire quiet = stable && moving <= 408 && ((size << 4) + (size << 2) <= key_cost);
    always_ff @(posedge clk) begin
        if (reset || terminal) begin
            bytes <= 0;
            moving <= 0;
            previous_inter <= reset || byte_abort || byte_key ? 0 : size[18:0];
            // A small anchor followed by a small first inter leaves room for
            // one higher-detail update. Never relax a pressured picture.
            light_pair <= BURST && !reset && !byte_abort && !byte_key && age == 0 &&
                          key_cost < 24'd540672 && size_actual < 8192;
            inter_pressure <= !reset && !byte_abort && !byte_key && expensive;
            if (reset || byte_abort) begin
                byte_key <= 1;
                age <= 0;
                stable <= 0;
                key_cost <= 0;
            end else if (byte_key) begin
                byte_key <= 0;
                age <= 0;
                stable <= 1;
                key_cost <= (size << 3) + (size << 1) + size;
            end else begin
                byte_key <= refresh_light || size >= REFRESH_BYTES || age >= 118 || (!quiet && age >= 28);
                age <= age + 1'b1;
                stable <= quiet;
            end
        end else begin
            // The exposure decision is available during the first strip,
            // before any block or entropy byte can have been produced.
            if (promote) byte_key <= 1;
            if (byte_valid && byte_ready) bytes <= bytes + 1'b1;
            if (levels_valid && levels_ready && changed && !(&moving)) moving <= moving + 1'b1;
        end
    end
endmodule
