`timescale 1ns/1ps
// Q80 anchor, optional Q128 inter residuals. 16x16 luma with a diagonal 8-frequency support and 8x8 chroma DC.
// Only the most recent key is retained. Each AC has a two-bit tag. Escape
// bytes are emitted and read in superblock/scan order, no pointer table.
// A dropped picture forces a new key through av2_stream.
module av2_ac_predict #(
    parameter int DEADZONE = 2,
    parameter int AC_DEADZONE = 3,
    parameter int KEEP_ONES = 25,
    parameter bit DETAIL = 1,
    parameter bit PRUNE_KEYS = 0,
    parameter bit MOTION = 0
) (
    input logic clk, reset, key, block_valid, pressure, thin_key, recover_detail,
    output logic block_ready,
    input logic [23:0] means,
    input logic [15:0] ysum,
    input logic [279:0] ac,
    output logic levels_valid,
    input logic levels_ready,
    output logic [32:0] levels,
    output logic [279:0] yac,
    output logic changed
);
    typedef enum logic [3:0] {IDLE, PREDICT, DIFFERENCE, MAGNITUDE, SCALE,
        FETCH, FINAL_AC, INVERSE, EDGES, OUTPUT_BLOCK} state_t;
    state_t state;
    logic [12:0] ordinal;
    logic [4:0] sb_x;
    logic first_row;
    wire [6:0] x = {sb_x,ordinal[2],ordinal[0]};
    wire [1:0] y = {ordinal[3],ordinal[1]};
    wire top_ok = !first_row || y != 0;
    wire left_ok = x != 0;
    assign block_ready = !reset && state == IDLE;
    wire take = block_valid && block_ready;
    // Edge RAM is only used during keys. High bytes hold U and V.
    (* ram_style="distributed" *) logic [27:0] north [0:127];
    logic [27:0] west [0:3];
    logic [27:0] above, left;
    (* ram_style="block" *) logic [93:0] anchor [0:8191];
    (* ram_style="block" *) logic [7:0] spill [0:32767];
    logic [93:0] stored;
    logic [23:0] source, pred;
    logic [15:0] total;
    logic [279:0] samples;
    logic [69:0] tags;
    logic [15:0] pointer;
    logic [5:0] pos;
    logic [7:0] extra, sampled;
    logic [1:0] tag_q;
    logic have_sample, detail_active, seen_large;
    wire [1:0] code = tags[1:0];

    // A small, symmetric adjustment on high-energy coefficients compensates
    // for the omitted high frequencies. It leaves magnitudes 0..15 unchanged.
    wire [7:0] magnitude = samples[7] ? -samples[7:0] : samples[7:0];
    wire [7:0] boost = DETAIL ? (magnitude + 8'd16) >> 5 : 8'd0;
    wire [7:0] enhanced = magnitude + boost;
    wire [7:0] capped = enhanced > 127 ? 8'd127 : enhanced;
    // Keep the first two AC positions on quiet blocks. The first
    // larger level enables unit levels later in this 16x16 block.
    wire trim = (thin_key ? pos > 12 : int'(pos) > KEEP_ONES) ||
                (PRUNE_KEYS && pos > 2 && !seen_large);
    wire [7:0] chosen = (key && capped == 1 && trim) ? 0 :
                        samples[7] ? -capped : capped;
    wire use_extra = capped > 1 && !pointer[15];
    wire [1:0] new_tag = chosen == 0 ? 0 : use_extra ? 3 : chosen[7] ? 2 : 1;
    wire [7:0] reduced = use_extra ? chosen : chosen == 0 ? 0 :
                         chosen[7] ? 8'hff : 8'd1;
    wire [7:0] ref_value = tag_q == 3 ? extra :
                           tag_q == 2 ? 8'hff : tag_q == 1 ? 8'd1 : 0;
    wire signed [8:0] ac_delta = $signed({sampled[7],sampled}) -
                                  $signed({ref_value[7],ref_value});
    // Q128 step 196 = 4 * 49. Keep the full signed difference until
    // after rounding. Its magnitude cannot exceed 254.
    wire [8:0] abs_ac = ac_delta[8] ? -ac_delta : ac_delta;
    wire [7:0] coarse = 8'((abs_ac + 9'd2) >> 2);
    // FETCH emits the preceding sample (pos=2,3 for scan positions 1,2).
    // FINAL_AC always holds the last, high-frequency coefficient.
    wire [8:0] ac_cutoff = recover_detail ? (pos <= 3 ? 1 : 2) : (detail_active ? 2 : 3);
    wire [7:0] inter_ac = abs_ac <= ac_cutoff ? 0 :
                          ac_delta[8] ? -coarse : coarse;
    wire [7:0] coded = key ? sampled : MOTION ? inter_ac :
        ac_delta > 127 ? 8'd127 : ac_delta < -127 ? 8'h81 :
        (int'(ac_delta) <= AC_DEADZONE && int'(ac_delta) >= -AC_DEADZONE) ? 0 :
        ac_delta[7:0];
    wire write_extra = state == FETCH && key && use_extra;
    always_ff @(posedge clk) begin
        if (take) begin
            above <= north[x];
            left <= west[y];
            if (!key) stored <= anchor[ordinal];
        end
        if (state == INVERSE && key) anchor[ordinal] <= {tags,source};
        if (write_extra) spill[pointer[14:0]] <= chosen;
        if (state == FETCH && !key) extra <= spill[pointer[14:0]];
    end

    wire [12:0] top_sum = {1'b0,above[11:0]};
    wire [12:0] left_sum = {1'b0,left[11:0]};
    wire [7:0] intra = top_ok && left_ok ? 8'((top_sum+left_sum+13'd16)>>5) :
                       top_ok ? 8'((top_sum+13'd8)>>4) :
                       left_ok ? 8'((left_sum+13'd8)>>4) : 8'd128;
    wire [23:0] intra_means;
    assign intra_means[7:0] = intra;
    for (genvar c=1;c<3;c++) begin : uv
        wire [7:0] a = above[4+8*c+:8];
        wire [7:0] b = left[4+8*c+:8];
        assign intra_means[8*c+:8] = top_ok && left_ok ?
            8'(({1'b0,a}+{1'b0,b}+9'd1)>>1) : top_ok ? a : left_ok ? b : 8'd128;
    end
    // Round |delta|/98 exactly using a 17-bit reciprocal. Delta is a
    // luma sum difference, or 128 times the rounded chroma difference.
    for (genvar c=0;c<3;c++) begin : quant
        localparam integer SHIFT = c == 0 ? 8 : 7;
        wire [7:0] base = pred[8*c+:8];
        wire [7:0] mean = source[8*c+:8];
        wire [15:0] observed = c==0 && key ? total : 16'(mean)<<SHIFT;
        logic signed [16:0] difference;
        logic [15:0] rounded;
        logic negative;
        wire [15:0] absolute = difference[16] ? -difference[15:0] : difference[15:0];
        wire [15:0] limit = MOTION && c != 0 ?
            (pressure ? 16'(6<<SHIFT) : 16'(3<<SHIFT)) :
            (c == 0 && recover_detail) ? 16'd256 : 16'(DEADZONE<<SHIFT);
        wire [15:0] scaled = MOTION && !key ? absolute >> 2 : absolute;
        wire [32:0] product = rounded * 17'd85599;
        wire [10:0] quantized = {1'b0,product[32:23]};
        always_ff @(posedge clk) begin
            if (state == DIFFERENCE)
                difference <= $signed({1'b0,observed}) - $signed(17'(base)<<SHIFT);
            if (state == MAGNITUDE) begin
                rounded <= !key && absolute <= limit ? 0 : scaled+16'd49;
                negative <= difference[16];
                if (c==0) begin
                    // Preserve textured residuals during slow motion when
                    // the previous inter stayed under the byte threshold.
                    changed <= absolute >= 16'd1536;
                    detail_active <= absolute >= (pressure ? 16'd1536 : 16'd768);
                end
            end
            if (state == SCALE)
                levels[11*c+:11] <= negative ? -quantized : quantized;
        end
    end

    logic done;
    logic [11:0] bottom_sum, right_sum;
    av2_ac_inverse #(.N(36)) inverse (
        .clk, .reset, .start(state == INVERSE && key), .pred(pred[7:0]),
        .dc(levels[10:0]), .ac(yac), .done, .bottom_sum, .right_sum
    );
    always_ff @(posedge clk) if (done) begin
        north[x] <= {source[23:8],bottom_sum};
        west[y] <= {source[23:8],right_sum};
    end

    assign levels_valid = !reset && state == OUTPUT_BLOCK;
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            ordinal <= 0;
            sb_x <= 0;
            first_row <= 1;
            pointer <= 0;
        end else case (state)
            IDLE: if (take) begin
                source <= means;
                total <= ysum;
                samples <= ac;
                state <= PREDICT;
            end
            PREDICT: begin
                pred <= key ? intra_means : stored[23:0];
                tags <= key ? 0 : stored[93:24];
                state <= DIFFERENCE;
            end
            DIFFERENCE: state <= MAGNITUDE;
            MAGNITUDE: state <= SCALE;
            SCALE: begin
                seen_large <= 0;
                pos <= 1;
                have_sample <= 0;
                state <= FETCH;
            end
            FETCH: begin
                if (capped > 1) seen_large <= 1;
                samples <= {8'd0,samples[279:8]};
                tags <= {key ? new_tag : 2'd0,tags[69:2]};
                pos <= pos + 1'b1;
                tag_q <= code;
                sampled <= key ? reduced : chosen;
                if (key ? use_extra : code == 3) pointer <= pointer + 1'b1;
                have_sample <= 1;
                if (have_sample) yac <= {coded,yac[279:8]};
                if (pos == 35) state <= FINAL_AC;
            end
            FINAL_AC: begin
                yac <= {coded,yac[279:8]};
                state <= INVERSE;
            end
            INVERSE: state <= key ? EDGES : OUTPUT_BLOCK;
            EDGES: if (done) state <= OUTPUT_BLOCK;
            OUTPUT_BLOCK: if (levels_ready) begin
                ordinal <= ordinal + 1'b1;
                if (&ordinal[3:0]) begin
                    sb_x <= sb_x == 29 ? 0 : sb_x+1'b1;
                    if (sb_x == 29) first_row <= 0;
                end
                state <= IDLE;
            end
            default: state <= IDLE;
        endcase
    end
endmodule
