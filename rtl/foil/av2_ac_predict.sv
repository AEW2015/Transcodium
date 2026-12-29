`timescale 1ns/1ps
// Rolling zero-motion residuals. Speculative passes never modify a reference.
module av2_ac_predict #(
    parameter integer WIDTH=320, HEIGHT=240, KEY_FLOOR=20
) (
    output wire [5:0] scan13,
    input wire [18:0] coeff13,
    input wire dump, output wire [127:0] dump_uv, output wire [255:0] dump_y,
    input wire half34,refreshed33,
    input logic [14:0] source_energy,
    input logic ref_load,
    input logic [12:0] ref_addr,
    input logic [255:0] ref_y,
    input logic [127:0] ref_color,
    output wire rec_valid,rec_uv_valid,
    output wire [9:0] rec_ord,
    output wire [3:0] rec_col,
    output wire [2:0] rec_row,
    output wire [15:0] rec_pair,
    output wire [1023:0] rec_color,
    input wire [79:0] moment,
    output wire [31:0] uv_ac,
    input wire alternate,
    output logic [35:0] trial_gain,
    input wire [11:0] quant_step,
    input wire [19:0] reciprocal,
    input wire clk, reset, key, trial, block_valid,
    input wire [7:0] deadzone,
    input wire [1:0] key_pass,
    input wire [4:0] refresh_phase,
    input wire [9:0] read_block,
    input wire [3:0] read_row,
    input wire row_start,
    output logic [127:0] reference,
    output wire filter_wr,
    output wire [12:0] filter_idx,
    output wire [255:0] filter_values,
    input wire final_key,
    output wire block_ready, filtered,
    input wire [23:0] means,
    input wire signed [16:0] ysum,
    input wire [431:0] ac,
    input wire [593:0] amplitudes,
    output wire levels_valid,
    input wire levels_ready,
    output logic [32:0] levels,
    output logic [431:0] yac
);
    // Values are elaboration constants in the FPGA build. The isolated
    // simulation sweep can override them to reuse the compiled harness.
    localparam logic [2:0] model=4;
    wire [7:0] key_price=deadzone;
    wire price_key=key && key_pass==0 && key_price!=0;
    localparam integer BLOCKS = WIDTH/64*((HEIGHT+63)/64)*16;
    localparam integer AW = $clog2(BLOCKS);
    typedef enum logic [3:0] {IDLE, PRED, DIFF, SCALE, QUANT, LAUNCH, RDO, INVERSE, PIXELS, EDGES, OUTPUT_BLOCK} state_t;
    state_t state;
    assign block_ready = !reset && state == IDLE;
    assign levels_valid = !reset && state == OUTPUT_BLOCK;
    logic [9:0] ordinal /* verilator public_flat_rd */;
    // Leave the old YUV predictor untouched for the selected blocks.
    // At price 255 every block is eligible for a 64x64 skip. Spread
    // intermediate prices over the scan, rotating the phase by frame.
    wire [4:0] rank = {ordinal[0],ordinal[2],ordinal[1],ordinal[3],ordinal[4]} + refresh_phase;
    wire hold_block = !key && &deadzone[7:5] && rank <= deadzone[4:0];
    logic [3:0] sx;
    logic first_row;
    wire [5:0] x = {sx,ordinal[2],ordinal[0]};
    wire [1:0] y = {ordinal[3],ordinal[1]};
    wire top_ok = !first_row || y != 0;
    wire left_ok = x != 0;
    logic [27:0] north [0:63], west [0:3], above, left;
    logic [15:0] chroma [0:BLOCKS-1], saved;
    logic [15:0] uv /* verilator public_flat_rd */;
    logic [23:0] source, pred;
    logic signed [16:0] total;
    wire [12:0] a_sum = {1'b0,above[11:0]};
    wire [12:0] b_sum = {1'b0,left[11:0]};
    wire [7:0] intra = top_ok && left_ok ? 8'((a_sum+b_sum+13'd16)>>5) :
                       top_ok ? 8'((a_sum+13'd8)>>4) :
                       left_ok ? 8'((b_sum+13'd8)>>4) : 8'd128;
    wire [23:0] intra_means;
    assign intra_means[7:0] = intra;
    // DC prediction uses the sums of eight bottom and right samples.
    wire [1023:0] uv_rows /* verilator public_flat_rd */;
    wire uv_commit /* verilator public_flat_rd */ = state==OUTPUT_BLOCK && !trial && levels_ready;
    for(genvar c=0;c<2;c++)begin: uv_pred
        logic [10:0] uv_north[0:63],uv_west[0:3];
        logic [10:0] side,foot;
        always_comb begin
            side=0;foot=0;
            for(int j=0;j<8;j++)begin
                side=side+11'(uv_rows[512*c+64*j+56+:8]);
                foot=foot+11'(uv_rows[512*c+448+8*j+:8]);
            end
        end
        wire [11:0] top={1'b0,uv_north[x]};
        wire [11:0] previous={1'b0,uv_west[y]};
        assign intra_means[8+8*c+:8]=top_ok && left_ok ?
            8'((top+previous+12'd8)>>4) : top_ok ? 8'((top+12'd4)>>3) :
            left_ok ? 8'((previous+12'd4)>>3) : 8'd128;
        always_ff @(posedge clk)if(key && uv_commit)begin
            uv_north[x]<=foot;
            uv_west[y]<=side;
        end
    end

    // The packet sequence or frame signals an equal U/V delta. Use
    // an independent reciprocal for chroma, with half-step rounding.
    (* syn_preserve=1 *) logic [11:0] uv_step;
    (* syn_preserve=1 *) logic [17:0] uv_recip;
    logic [11:0] next_uv_step35;
    logic [17:0] next_uv_recip35;
    always_comb begin
        case(quant_step)
            12'd176: begin next_uv_step35=12'd88; next_uv_recip35=18'd190651; end
            12'd264: begin next_uv_step35=12'd132; next_uv_recip35=18'd127101; end
            12'd288: begin next_uv_step35=12'd144; next_uv_recip35=18'd116509; end
            12'd312: begin next_uv_step35=12'd156; next_uv_recip35=18'd107547; end
            12'd392: begin next_uv_step35=12'd196; next_uv_recip35=18'd85599; end
            12'd496: begin next_uv_step35=12'd248; next_uv_recip35=18'd67651; end
            12'd624: begin next_uv_step35=12'd312; next_uv_recip35=18'd53774; end
            12'd784: begin next_uv_step35=12'd392; next_uv_recip35=18'd42800; end
            12'd880: begin next_uv_step35=12'd440; next_uv_recip35=18'd38131; end
            12'd992: begin next_uv_step35=12'd496; next_uv_recip35=18'd33826; end
            12'd1120: begin next_uv_step35=12'd560; next_uv_recip35=18'd29960; end
            default: begin next_uv_step35=quant_step;next_uv_recip35=0;end
        endcase
    end
    // No spatial data are consumed until the first prediction.
    always_ff @(posedge clk)begin
        uv_step<=next_uv_step35;
        uv_recip<=next_uv_recip35;
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk) if(!reset && (state==SCALE || state==QUANT || state==LAUNCH || state==RDO))
        assert(uv_step==next_uv_step35 && uv_recip==next_uv_recip35);
`endif
    wire [5:0] color_keep;
    wire [71:0] color_projection;
    wire [31:0] color_candidates;
    wire [25:0] color_gain;
    // Luma DC is a signed sum of residuals. For intra, AC ignores the
    // spatially constant prediction, so subtract that constant here.
    for (genvar c=0;c<3;c++) begin : quant
        localparam integer SHIFT = c == 0 ? 8 : 7;
        wire [7:0] base = pred[8*c+:8];
        wire [7:0] mean = source[8*c+:8];
        wire signed [16:0] observed = c==0 ? total : $signed(17'(mean)<<SHIFT);
        logic signed [16:0] difference;
        logic [12:0] rounded;
        logic negative;
        wire [15:0] absolute = difference[16] ? -difference[15:0] : difference[15:0];
        wire [15:0] limit = c==0 ? 0 : 16'(deadzone)<<SHIFT;
        if(c!=0)begin: dc_keep
            assign color_projection[12*(c-1)+:12]=difference[15:4];
        end
        wire [32:0] product = rounded * reciprocal;
        wire [10:0] quantized = 11'(product[32:24]);
        logic [15:0] uv_numerator;
        wire [33:0] uv_product=uv_numerator*uv_recip;
        always_ff @(posedge clk) begin
            if (state == DIFF)
                difference <= observed - $signed(17'(base)<<SHIFT);
            if (state == SCALE) begin
                rounded <= !key && absolute <= limit ? 0 : 13'(absolute>>4)+13'(quant_step[11:4]);
                uv_numerator<=(absolute>>1)+(16'(uv_step)>>1);
                negative <= difference[16];
            end
            if (state == QUANT)
                levels[11*c+:11] <= hold_block ||
                    (key && (deadzone==255 || (deadzone>=48 &&
                    absolute<=(16'(deadzone-8'd47)<<(c==0 ? 6 : 5))))) ? 0 :
                    c==0 ? (negative ? -quantized : quantized) :
                    (negative ? -11'(uv_product[33:24]) : 11'(uv_product[33:24]));
            if (c!=0 && state==RDO && rdo_done && !key && !color_keep[c==1 ? 0:1])
                levels[11*c+:11]<=0;
            if (c==0 && state==RDO && rdo_done && !key) levels[11*c+:11]<=dc_new;
        end
    end

    wire [15:0] loaded_mean;
    av2_uv_rows #(.BLOCKS(BLOCKS),.MIN_LEVEL(2),.KEY_MIN(2)) color (
        .dump,.dump_uv,.ref_load,.ref_color,.ref_addr(ref_addr[AW+2:0]),.loaded_mean,
        .keep(color_keep[5:2]),.projections(color_projection[71:24]),.candidates(color_candidates),
        .clk,.reset,.visit(block_ready && block_valid),.difference(state==DIFF),
        .scale(state==SCALE),.quant(state==QUANT),.inverse(state==INVERSE && !trial),
        .commit(uv_commit),.key,.omit(hold_block || (key && deadzone>=36)),
        .ordinal(ordinal[AW-1:0]),.moment,.step(uv_step),.reciprocal(uv_recip),
        .price(deadzone),.predictor(pred[23:8]),.dc(levels[32:11]),
        .ac(uv_ac),.avg(uv),.result(uv_rows),.gain()
    );

    // One 3-bit saturating age per spatial block, indexed in SB order.
    // Key probes set constant zero. Dry inter probes never write.
    (* ram_style="distributed" *) logic [2:0] delay9[0:BLOCKS-1];
    logic [2:0] wait9;
    always_ff @(posedge clk)begin
        if(block_ready && block_valid)
            wait9<=key ? 3'b0 : delay9[ordinal[AW-1:0]];
        if(uv_commit && !reset)
            delay9[ordinal[AW-1:0]]<=key || |yac ? 0 :
                                    (&wait9 ? wait9 : wait9+1'b1);
    end
    logic [14:0] activity;
    always_ff @(posedge clk)if(block_ready && block_valid)activity<=source_energy;
    logic [593:0] scores;
    wire [431:0] ac_new;
    wire [10:0] dc_new;
    wire [16:0] abs_dc = total[16] ? -total : total;
    wire rdo_done;
    wire [25:0] block_gain;
    // In this GOP alternate means a changed price, not changed syntax costs.
    wire alt34=alternate && !half34;
    av2_uv_price #(.SHIFT(4)) prices (
        .clk,.reset,.start(state==LAUNCH),.alternate(alt34),.price(deadzone),.step(uv_step),
        .projection(color_projection),.levels({color_candidates,levels[32:11]}),
        .keep(color_keep),.gain(color_gain)
    );
    always_ff @(posedge clk)
        if (reset) trial_gain<=0;
        else if (state==RDO && rdo_done && !key) trial_gain<=trial_gain+36'(block_gain)+36'(color_gain);
    always_ff @(posedge clk) if (block_ready && block_valid) scores <= amplitudes;
    av2_rdo #(.STEP(49)) rdo (.scan13,.coeff13,.omit13(hold_block),.stale(refreshed33 ? 3'd0 : wait9),.activity,.quant_step,.alternate(alt34),.block_gain,.half34,
        .clk,.reset,.start(state==LAUNCH),.deadzone(key ? key_price : deadzone),
        .model(key ? 3'd0 : model),
        .dc(key ? 11'd0 : levels[10:0]),.dc_amp(key ? 11'd0 : abs_dc[15:5]),.ac(yac),.amplitudes(scores),
        .selected(ac_new),.dc_out(dc_new),.valid(rdo_done)
    );
    // Bit 0 enables the key extension. Bit 1 enables inter.
`ifdef TEXTURE_SWEEP
    logic [1:0] texture;
    initial if (!$value$plusargs("texture=%d",texture)) texture=2'd3;
`else
    localparam logic [1:0] texture=2'd3;
`endif
    for (genvar i=0;i<54;i++) begin : quant_ac
        wire [7:0] value = ac[i*8+:8];
        wire [7:0] magnitude = value[7] ? -value : value;
        wire [8:0] threshold = key && !price_key ? (key_pass==0 ? 0 : key_pass==1 ? 1 : 255) : 0;
        always_ff @(posedge clk) if (block_ready && block_valid)
            yac[i*8+:8] <= (i>=35 && !(key ? texture[0] : texture[1])) ||
                hold_block || 9'(magnitude) <= threshold ? 0 : value;
        else if (state==RDO && rdo_done) yac[i*8+:8] <= ac_new[i*8+:8];
    end

    wire [3:0] col;
    wire [2:0] row;
    wire valid, done;
    wire signed [12:0] delta, reflected;
    av2_ac_inverse inverse (.quant_step,
        .clk, .reset, .start(state == INVERSE && !trial),
        .dc(levels[10:0]), .ac(yac), .col, .row, .valid, .delta, .reflected, .done
    );
    function automatic [7:0] clip(input logic signed [13:0] value);
        return value[13] ? 0 : |value[12:8] ? 255 : value[7:0];
    endfunction
    logic signed [12:0] dt, db;
    logic [3:0] cx /* verilator public_flat_rd */;
    logic [2:0] ry /* verilator public_flat_rd */;
    logic store /* verilator public_flat_rd */;
    logic [11:0] bottom, right;
    wire [15:0] pixels [0:15];
    wire [15:0] old = key ? {2{pred[7:0]}} : pixels[cx];
    wire [7:0] high_px /* verilator public_flat_rd */ = clip(14'(dt)+$signed({6'd0,old[7:0]}));
    wire [7:0] low_px /* verilator public_flat_rd */ = clip(14'(db)+$signed({6'd0,old[15:8]}));
    // Sixteen columns, two mirrored rows per word. Forward reads an
    // entire row. Inverse reads and overwrites only one lane per clock.
    wire [AW+2:0] addr = valid ? {ordinal[AW-1:0],row} :
                                  {read_block[AW-1:0],read_row[2:0]^{3{read_row[3]}}};
    logic row_half, latched;
    always_ff @(posedge clk) begin
        row_half <= read_row[3];
        latched <= row_start;
    end

    // Uniform 16x16 luma transform edges, both directions at zero delta.
    // q and side thresholds for the eight legal quantizer banks.
    wire filter_rd;
    wire [255:0] pairs;
    assign dump_y=pairs;
    wire filter_start=final_key && uv_commit && ordinal==10'(BLOCKS-1);
    wire [5:0] side=quant_step==176 ? 3 : quant_step==264 ? 4 : quant_step==288 ? 5 : quant_step==312 ? 6 : quant_step==392 ? 8 :
                     quant_step==496 ? 11 : quant_step==624 ? 13 :
                     quant_step==784 ? 16 : quant_step==880 ? 17 :
                     quant_step==992 ? 18 : 19;
    av2_filter_frame #(.WIDTH(WIDTH),.HEIGHT(HEIGHT)) filter_frame(
        .clk,.reset,.start(filter_start),.finished(filtered),.rd(filter_rd),.wr(filter_wr),
        .q(quant_step[11:6]),.side,.address(filter_idx),.from_ram(pairs),.to_ram(filter_values)
    );
    // Register the private reference write only. Reconstruction output,
    // edge prediction and block retirement retain their original timing.
    logic store_px13;
    logic [AW+2:0] px_addr13;
    logic [3:0] px_col13;
    logic [15:0] px_word13;
    always_ff @(posedge clk)begin
        store_px13<=store && !reset;
        px_addr13<={ordinal[AW-1:0],ry};
        px_col13<=cx;
        px_word13<={low_px,high_px};
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && store_px13)begin
        assert(!ref_load && !filter_wr);
        if(valid && col==px_col13)assert(addr!=px_addr13);
    end
`endif
    for (genvar i=0;i<16;i++) begin : columns
        wire [15:0] pair;
        wire [AW+2:0] ra=dump ? ref_addr[AW+2:0] : filter_rd ? filter_idx[AW+2:0] : addr;
        wire [AW+2:0] wa=filter_wr ? filter_idx[AW+2:0] : ref_load ? ref_addr[AW+2:0] : px_addr13;
        wire [15:0] wd=filter_wr ? filter_values[16*i+:16] : ref_load ? ref_y[16*i+:16] : px_word13;
        banks13 #(.W(16)) pixels13(.clk,.ra,.wa,.wd,.q(pair),
            .re(dump || filter_rd || row_start || (valid && col==i)),
            .we(filter_wr || ref_load || (store_px13 && px_col13==i)));
        always_ff @(posedge clk) begin
            if (latched) reference[8*i+:8] <= key ? 0 : row_half ? pair[15:8] : pair[7:0];
        end
        assign pixels[i] = pair;
        assign pairs[i*16+:16]=pair;
    end
    always_ff @(posedge clk) begin
        store <= valid && !reset;
        cx <= col;
        ry <= row;
        dt <= delta;
        db <= reflected;
        if (state == INVERSE) begin
            bottom <= 0;
            right <= 0;
        end else if (store) begin
            if (ry==0) bottom <= bottom+12'(low_px);
            if (cx==15) right <= right+12'(high_px)+12'(low_px);
        end
        if (ref_load && ref_addr[2:0]==7) chroma[ref_addr[AW+2:3]]<=loaded_mean;
        else if (state == OUTPUT_BLOCK && !trial) begin
            chroma[ordinal[AW-1:0]] <= uv;
            north[x] <= {uv,bottom};
            west[y] <= {uv,right};
        end
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            ordinal <= 0;
            sx <= 0;
            first_row <= 1;
        end else case (state)
            IDLE: if (block_valid) begin
                source <= means;
                total <= ysum;
                above <= north[x];
                left <= west[y];
                saved <= chroma[ordinal[AW-1:0]];
                state <= PRED;
            end
            PRED: begin
                pred <= key ? intra_means : {saved,8'd0};
                state <= DIFF;
            end
            DIFF: state <= SCALE;
            SCALE: state <= QUANT;
            QUANT: state <= key && !price_key ? INVERSE : LAUNCH;
            LAUNCH: state <= RDO;
            RDO: if (rdo_done) state <= INVERSE;
            INVERSE: state <= trial ? OUTPUT_BLOCK : PIXELS;
            PIXELS: if (done) state <= EDGES;
            EDGES: state <= OUTPUT_BLOCK;
            OUTPUT_BLOCK: if (levels_ready) begin
                ordinal <= ordinal + 1'b1;
                if (&ordinal[3:0]) begin
                    sx <= sx == 4'(WIDTH/64-1) ? 0 : sx+1'b1;
                    if (sx == 4'(WIDTH/64-1)) first_row <= 0;
                end
                state <= IDLE;
            end
            default: state <= IDLE;
        endcase
    end
    assign rec_valid=store && !trial;
    assign rec_ord=ordinal;
    assign rec_col=cx;
    assign rec_row=ry;
    assign rec_pair={low_px,high_px};
    assign rec_uv_valid=uv_commit;
    assign rec_color=uv_rows;
endmodule
