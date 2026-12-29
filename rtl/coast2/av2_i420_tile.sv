`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
// Banked per-frame Q, luma and chroma AC, rolling reference. Tested at 320x240.
// Encode to the next SB64 boundary vertically.
// Accept Y, U, V planes in raster order, four samples per beat, low byte first.
// Reset starts a fresh key. Early or missing in_last returns one abort beat.
module av2_i420_tile #(
    parameter integer WIDTH=320, HEIGHT=240, GOP=30, DEADZONE=2,
    parameter integer KEY_FLOOR=(WIDTH == 320 ? 0 : 1), parameter bit RATE_CONTROL=1
) (
    input wire texture38,input wire [13:0] cap34,input wire load34,
    input wire refresh33,quiet32,sparse32,both34,
    output wire filter_wr,
    output wire [12:0] filter_idx,
    output wire [255:0] filter_values,
    input wire dump, output wire [127:0] dump_uv, output wire [255:0] dump_y,
    input logic [2:0] key_bank, inter_bank,
    input logic [1:0] adaptive_q,
    output logic [7:0] signaled_q,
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
    input logic mv_write,
    input logic [9:0] mv_addr,
    input logic [14:0] mv_data,
    input logic fx_reset,fx_active,fx_first,
    input logic [1:0] fx_x,fx_y,
    input logic [71:0] fx_samples,
    output logic fx_valid,
    output logic [31:0] fx_pixels,
    input logic session,
    input logic [4:0] slots,
    input logic history_clear, history_load,
    input logic [15:0] history_bytes,
    output wire [19:0] room9,
    output wire [31:0] backlog9,
    output wire [20:0] rolling9,
    input logic [13:0] motion_cap,
    input logic scale_reserve,
    output logic allow_motion,
    output logic [14:0] minimum,
    output logic [15:0] key_measure,
    input logic [13:0] rate, key_limit,
    input logic [1:0] allocation,
    output logic [18:0] queued,
    output logic [13:0] balance,
    output logic [4:0] frame_no,
    output logic violated,
    output logic [7:0] price_used,
    output logic [15:0] committed_bytes,
    input wire clk, reset,
    input wire in_valid, in_last,
    input wire [31:0] in_data,
    output wire in_ready,
    output wire tile_valid, tile_last, tile_key, tile_error,
    output wire [7:0] tile_data,
    input wire tile_ready
);
    localparam integer COLS = WIDTH/16;
    localparam integer ROWS = (HEIGHT+15)/16;
    localparam integer AW = $clog2(COLS*ROWS);
    localparam integer CW = $clog2(COLS);
    localparam integer GH = $clog2(GOP+1);
    typedef enum logic [2:0] {LOAD, READ_BLOCKS, DRAIN, FAULT, SCORE, CHOOSE, RESTART, COMPARE} phase_t;
    phase_t phase;
    logic [GH-1:0] age;
    assign tile_key = age == 0 || refresh33;

    // Keep luma words for AC trials and accumulate DC means as rows arrive.
    logic [1:0] plane;
    logic [9:0] x,y;
    logic [11:0] running;
    logic [AW-1:0] row_base;
    wire luma = plane == 0;
    wire [CW-1:0] column = luma ? CW'(x >> 4) : CW'(x >> 3);
    wire first_line = luma ? y[3:0] == 0 : y[2:0] == 0;
    wire end_segment = luma ? &x[3:2] : x[2];
    wire end_line = x == (luma ? 10'(WIDTH-4) : 10'(WIDTH/2-4));
    wire end_plane = y == (luma ? 10'(HEIGHT-1) : 10'(HEIGHT/2-1)) && end_line;
    wire final_line = y == (luma ? 10'(HEIGHT-1) : 10'(HEIGHT/2-1));
    wire end_band = final_line || (luma ? &y[3:0] : &y[2:0]);
    wire last_word = plane == 2 && end_plane;
    wire half_band = HEIGHT%16 == 8 && final_line;
    wire [9:0] four = 10'(in_data[7:0]) + 10'(in_data[15:8]) +
                      10'(in_data[23:16]) + 10'(in_data[31:24]);
    wire [11:0] segment = running + 12'(four);
    (* syn_ramstyle="distributed" *) logic [15:0] sums [0:COLS-1];
    wire [15:0] total = (first_line ? 16'd0 : sums[column]) + 16'(segment);
    // A half-visible band uses the average of its real rows. Unseen
    // complete blocks below the visible image are neutral.
    wire [7:0] mean = luma ?
        (half_band ? 8'((total+16'd64)>>7) : 8'((total+16'd128)>>8)) :
        (half_band ? 8'((total+16'd16)>>5) : 8'((total+16'd32)>>6));
    wire [AW-1:0] write_addr = row_base + AW'(column);
    assign in_ready = phase == LOAD && !reset;
    wire take = in_valid && in_ready;
    always_ff @(posedge clk) begin
        if (!reset && take && end_segment) sums[column] <= total;
        if (reset || phase != LOAD) begin
            x <= 0; y <= 0; plane <= 0; running <= 0; row_base <= 0;
        end else if (take) begin
            running <= end_segment ? 0 : segment;
            x <= end_line ? 0 : x+10'd4;
            if (end_line) begin
                y <= end_plane ? 0 : y+1'b1;
                if (end_plane) begin
                    row_base <= 0;
                    plane <= plane+1'b1;
                end else if (end_band) row_base <= row_base+AW'(COLS);
            end
        end
    end

    // Read three planes together in Morton order within an SB64.
    logic [3:0] sub, sx, sy;
    wire [5:0] bx = {sx,sub[2],sub[0]};
    wire [5:0] by = {sy,sub[3],sub[1]};
    wire padded = by >= 6'(ROWS);
    wire [AW-1:0] read_addr = padded ? 0 : AW'(by)*AW'(COLS)+AW'(bx);
    wire final_block = sx == 4'(WIDTH/64-1) && sy == 4'((HEIGHT+63)/64-1) && &sub;
    logic pending, neutral;
    wire block_ready, filtered;
    wire dct_done;
    wire trial;
    logic [1:0] key_pass;
    logic key_accept;
    wire dry_inter = trial && !tile_key;
    wire advance = !pending || (block_ready && dct_done);
    wire fetch = phase == READ_BLOCKS && (dry_inter ? advance : (!pending && block_ready));
    wire [79:0] moment;
    wire [31:0] uv_ac,syn_uv;
    av2_uv_moment #(.COLS(COLS),.ROWS(ROWS)) moments (
        .clk,.take,.fetch,.neutral,.plane,.row(y[2:0]),.end_segment,.half_band,
        .column,.write_addr,.read_addr,.segment,.samples(in_data),.moment
    );
    wire [23:0] means;
    for (genvar p=0;p<3;p++) begin : planes
        (* syn_ramstyle="block_ram" *) logic [7:0] ram [0:COLS*ROWS-1];
        logic [7:0] read_data;
        always_ff @(posedge clk) begin
            if (take && end_segment && end_band && plane == p) ram[write_addr] <= mean;
            if (fetch) read_data <= ram[read_addr];
        end
        assign means[p*8+:8] = neutral ? 8'd128 : read_data;
    end
    // Four 32-bit reads feed a row. A partially visible 16-row block
    // repeats its first eight rows. The bottom padding SB uses neutral Y.
    localparam integer LA = $clog2(WIDTH*HEIGHT/4);

    logic [LA-1:0] wr;
    logic [5:0] beat;
    wire stage_reset;
    logic reading, read_valid, row_valid, gap;
    // Five pairs of horizontal frequencies. Hold the next word address
    // for a clock between adjacent rows to preserve row_valid cadence.
    wire read_fire = reading && !gap;
    always_ff @(posedge clk)
        gap <= !stage_reset && read_fire && (&beat[1:0]);
    logic [5:0] col, row;
    logic [1:0] part;
    logic [31:0] fetched;
    logic [127:0] row_data;
    wire [9:0] line_idx = {row,beat[5:2]};
    wire [9:0] line_visible = line_idx >= 10'(HEIGHT) ? line_idx - 10'd8 : line_idx;
    wire [LA-1:0] addr = neutral ? 0 : LA'(line_visible)*LA'(WIDTH/4)+LA'({col,beat[1:0]});
    wire signed [16:0] ysum;
    logic [9:0] read_block;
    wire [127:0] reference;
    always_ff @(posedge clk) if (fetch)
        read_block <= 10'(sy)*10'(WIDTH/4) + {2'd0,sx,sub};
    av2_luma #(.LA(LA)) source_pixels(.clk,.we(take && luma),.re(read_fire),
        .wr,.rd(addr),.data(in_data),.q(fetched));
    wire [431:0] ac;
    wire [593:0] amplitudes;
    wire [5:0] scan13;
    wire [18:0] coeff13;

    always_ff @(posedge clk) begin

        if (reset || phase != LOAD) wr <= 0;
        else if (take && luma) wr <= wr+1'b1;
        if (stage_reset) begin
            reading <= 0; read_valid <= 0; row_valid <= 0;
        end else begin
            read_valid <= read_fire;
            part <= beat[1:0];
            row_valid <= read_valid && part == 3;
            if (read_valid) row_data[part*32+:32] <= neutral ? 32'h80808080 : fetched;
            if (fetch) begin
                col <= bx; row <= by; beat <= 0; reading <= 1;
            end else if (read_fire) begin
                beat <= beat+1'b1;
                if (&beat) reading <= 0;
            end
        end
    end
    // Select during LOAD and hold the bank across every trial and commit.
    // Remaining byte credit is the only feedback, no future frame samples.
    wire [14:0] source_energy;
    av2_activity meter(.clk,.reset(stage_reset),.valid(row_valid),.pixels(row_data),.energy(source_energy));
    // Measure one complete key trial at Q160 before the bounded price search.
    // Every pixel and every syntax context is regenerated after bank selection.
`ifdef PARITY9_SWEEP
    logic [2:0] key9;
    initial if(!$value$plusargs("key9=%d",key9))key9=1;
`else
    localparam logic [2:0] key9=1;
`endif
    wire [7:0] probe_price9=key9==2 ? 6 : key9==3 ? 14 : key9==4 ? 12 : 10;
    logic sizing9;
    wire [2:0] busy9=key9==4 ? 3'd4 : 3'd6;
    logic [2:0] bank;
    wire gate9;
    av2_admit9 admit(.balance,.rate,.age(frame_no),.slots,.queued,.cap(motion_cap),.scaled(scale_reserve),.allow_motion(gate9),.minimum);
    wire [19:0] reserve9=scale_reserve ? 20'd64+((20'(motion_cap)+7)>>3) : 20'd210;
    assign allow_motion=gate9 && (reserve9<<5)-(reserve9<<1)<=room9;
    logic [11:0] quant_step;
    logic [19:0] reciprocal;
    wire [18:0] pace=(19'd30-19'(age))*19'(rate);
    wire [18:0] credit=19'(balance)*19'd30;
    logic [18:0] room;
    logic [7:0] prior_price;
    logic coarse34;
    logic [2:0] permit34;
`ifdef TUNE34
    initial if(!$value$plusargs("permit34=%d",permit34))permit34=0;
`else
    always_comb permit34=3'd1;
`endif
    wire high34=half_gop34&&both34&&(permit34==2||(permit34!=0&&prior_price>=10));
    wire apply34=age==2?high34:coarse34;
    always_ff @(posedge clk)begin
        if(session||refresh33)coarse34<=0;
        else if(phase==LOAD&&age==2)coarse34<=high34;
    end
    wire [2:0] bank34=prior_price<4 ? 0 : prior_price<12 ? 3 : 7;

    // A mean of 448 B = 512 - 64. Use the steady LOAD interval
    // to register the carry before driving the bank and quantizer mux.
    logic [4:0] left;
    logic surplus34;
    wire [13:0] floor34=(14'(left)<<8)+(14'(left)<<7);
    logic spare34;
    logic late36;
    // Only the already-supported quantizer banks and price search are enabled.
    // LOAD lasts many cycles. Keep the threshold away from the entropy path.
    always_ff @(posedge clk) begin
        if(session)late36<=0;
        else if(phase==LOAD)late36<=!tile_key && left<=2 && balance>=floor34;
    end
    always_ff @(posedge clk)begin
        if(session)spare34<=0;
        else if(phase==LOAD && left==6)spare34<=balance>floor34 && !refreshed33;
        surplus34<=spare34 && left<=6;
    end
    wire done;
    logic [7:0] deadzone;
    always_ff @(posedge clk) begin
        if(session) prior_price<=31;
        else if(done && !tile_key) prior_price<=deadzone;
    end
    always_ff @(posedge clk) if(phase==LOAD) begin
        if(tile_key) bank<=key9==0 ? key_bank : 3'd2;
        else if(surplus34 || late36) bank<=3'd0;
        else if(bank8!=0 && age>1) bank<=sparse32 ? budget_bank : apply34 ? bank34 : q8;
        else if(adaptive_q==0) bank<=inter_bank;
        else if(adaptive_q==3) bank<=prior_price<5 ? 0 : prior_price<9 ? 2 : prior_price<14 ? 4 : inter_bank;
        else if(credit > pace+19'd14400) bank<=adaptive_q>=2 ? 3'd0 : 3'd1;
        else if(credit > pace+19'd6000) bank<=3'd2;
        else if(credit > pace) bank<=3'd3;
        else bank<=inter_bank;
    end else if (phase==CHOOSE && sizing9) begin
        // The Q160 sizing pass is already paid for. A small overshoot
        // admits Q176. Real packet and queue guards are unchanged.
        bank<=final_cost>16'(key_limit) ?
              (!refresh33 && final_cost<=16'd2362 ? 3'd4 : busy9) :
              (key9==5 && final_cost<16'(key_limit)-(16'(key_limit)>>2)) ? 3'd0 : key_bank;
    end
    logic refreshed33;
    localparam [4:0] end33=5'd3;
    localparam [7:0] qfine33=8'd138;
    (* syn_preserve=1 *) logic usefine33;
    // Frame age changes only at commit. Capture during the long raster load.
    (* syn_preserve=1 *) logic q124_35;
    always_ff @(posedge clk) if(phase==LOAD) q124_35<=(surplus34 && !tile_key && left==1) || late36;
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && (row_valid || done))
        assert(q124_35==((surplus34 && !tile_key && left==1) || late36));
`endif
    always_ff @(posedge clk)if(phase==LOAD)
        usefine33<=!tile_key && (surplus34 || late36 || (refreshed33 && left<=end33));
    always_comb begin
        case (bank)
            3'd0: if(q124_35)begin
                quant_step=12'd176; reciprocal=20'd762601; signaled_q=8'd124;
            end else if(usefine33 && qfine33==8'd138)begin
                quant_step=12'd264; reciprocal=20'd508401; signaled_q=8'd138;
            end else if(usefine33 && qfine33==8'd141)begin
                quant_step=12'd288; reciprocal=20'd466034; signaled_q=8'd141;
            end else begin quant_step=12'd312; reciprocal=20'd430186; signaled_q=8'd144; end
            3'd1: begin quant_step=12'd392; reciprocal=20'd342393; signaled_q=8'd152; end
            3'd2: begin quant_step=12'd496; reciprocal=20'd270601; signaled_q=8'd160; end
            3'd3: begin quant_step=12'd624; reciprocal=20'd215093; signaled_q=8'd168; end
            3'd4: begin quant_step=12'd784; reciprocal=20'd171197; signaled_q=8'd176; end
            3'd5: begin quant_step=12'd880; reciprocal=20'd152521; signaled_q=8'd180; end
            3'd6: begin quant_step=12'd992; reciprocal=20'd135301; signaled_q=8'd184; end
            3'd7: begin quant_step=12'd1120; reciprocal=20'd119838; signaled_q=8'd188; end
        endcase
    end
    av2_ac_forward forward (.texture38,.key35(tile_key||refreshed33),.age35(frame_no),.scan13,.coeff13,.quant_step,.reciprocal,
        .clk, .reset(stage_reset), .row_valid, .row_data, .reference, .done(dct_done),
        .take(dct_done && block_ready), .ysum, .amplitudes, .ac
    );
    wire raw_ready, raw_valid, raw_last, raw_error;
    wire [7:0] raw_byte;
    assign done = tile_valid && tile_ready && tile_last;
    wire clear = reset || done;

    // Up to two key probes. Intra passes fully reconstruct for prediction.
    // Unpublished intra pixels are never read by subsequent inter pictures.
    // Inter probes are read-only. Count every OBU byte in the 30-picture GOP.
    localparam integer WINDOW = 30;
    localparam integer BYTES = WIDTH == 320 ? 10500 : 16000;
    wire [13:0] budget=balance;
    logic [14:0] size;
    logic [7:0] lo, hi;

    // 6 price probes and 2 alternate probes, eight total.
    function automatic logic [7:0] price_of(input logic [7:0] index);
        price_of = index<48 ? index :
            index<56 ? 8'd49+{4'b0,index[2:0],1'b0} :
            index<60 ? {2'b01,index[1:0],4'b1111} :
                       {1'b1,index[1:0],5'b11111};
    endfunction
    logic [7:0] price_index;
    // Probes do not write reference memory. Keep only the best tuple.
    logic [1:0] probe;
    logic [7:0] kept_dz;
    logic kept_alt;
    logic [35:0] kept_gain, measured_gain;
    logic [15:0] kept_cost;
    wire [35:0] trial_gain;
    // Latch the opening allowance, never a later refresh key.
    logic half_gop34;
    always_ff @(posedge clk)begin
        if(session)half_gop34<=0;
        else if(!reset && frame_no==0 && tile_key)half_gop34<=key_limit==960;
    end
    wire half_inter34=(half_gop34 || surplus34 || late36) && !tile_key;
    wire fine34=half_inter34 && deadzone>0 && deadzone<63;
    wire probing = probe==1 || probe==2;
    wire alternate /* verilator public_flat_rd */ = probing || (probe==3 && kept_alt);
    localparam logic [7:0] cap42=8'd4;
    logic spent42,accepted42;
    wire [17:0] best_pair42;
    logic [17:0] reserved42;
    wire have42=reserved42[8:0]!=511;
    wire ninth42=probe==3 && have42 && !spent42;
    wire permit42=probe==3 && (ninth42 || accepted42);
    assign trial = RATE_CONTROL && (tile_key ? !key_accept : lo != hi || probing || ninth42);
    localparam logic [15:0] KEY_TARGET=WIDTH==320 ? 16'd3600 : 16'd4800;
    wire end_pass = raw_valid && raw_ready && raw_last;
    wire reject_pass = trial && raw_error;
    // Byte count includes current beat and 1/2/3-byte LEB128.
    wire [15:0] obu_body = {1'b0,size} + (tile_key ? 16'd8 : 16'd10);
    wire [15:0] cost = obu_body + (tile_key ? 16'd25 : 16'd2)
                        + (obu_body >= 16384 ? 16'd3 : obu_body >= 128 ? 16'd2 : 16'd1);
    logic [19:0] total_cost;
    logic [15:0] final_cost;
    always_ff @(posedge clk) begin
        if (reject_pass) final_cost <= 16'd30000;
        else if (end_pass) final_cost <= cost;
        total_cost <= 20'(final_cost)*20'(left);
    end
    always_ff @(posedge clk)
        if (end_pass || reject_pass) measured_gain <= trial_gain;
    wire [7:0] price = WIDTH==320 ? (deadzone>63 ? 8'd126 : deadzone<<1) : deadzone;
    wire [19:0] share = {6'd0,budget};
    wire [19:0] allowed = left<=6 ? share :
                  price>=64 ? share<<1 :
                  price>=48 ? share+(share>>1) :
                  price>=36 ? share+(share>>2) :
                  price>=28 ? share+(share>>3) :
                  price>=16 ? share :
                  price>=8 ? share-(share>>3) : share-(share>>2);
    // Key and inter decisions use the actual packet length from a dry pass.
    wire [19:0] tail_bytes=(20'(left)-1'b1)*20'd32;
    wire [20:0] packet_units=21'(final_cost)*21'd30;
    wire [20:0] actual_units9=21'(cost)*21'd30;
    wire fits9;
    logic push13;
    logic [15:0] committed13;
    always_ff @(posedge clk) begin
        push13<=!history_clear && (history_load || (done && !tile_error));
        committed13<=history_load ? history_bytes : cost;
    end
    av2_window9 history(.clk,.clear(history_clear),
        .commit(push13),
        .bytes(committed13),.rate,.slots,
        .rolling(rolling9),.backlog(backlog9),.room30(room9),.fits(fits9));
    // The channel and rolling limits cannot change during a trial.
    logic [19:0] rolling_limit;
    logic [18:0] ledger_limit;
    logic unsafe,over;
    always_ff @(posedge clk)begin
        rolling_limit<=room9;
        ledger_limit<=room;
        if(phase==SCORE)
            unsafe<=packet_units>21'(rolling_limit) || packet_units>21'(ledger_limit) || 20'(final_cost)+tail_bytes>share;
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && phase==SCORE)begin
        assert(room9==rolling_limit && ledger_limit==room);
    end
`endif
    // Keep the per-frame limits hard. The proposed allowance is soft.
    // Earlier inter references can help subsequent frames in this low-delay chain.
`ifdef INTER8_SWEEP
    logic [2:0] policy8, bank8;
    initial begin
        if(!$value$plusargs("pace8=%d",policy8))policy8=0;
        if(!$value$plusargs("bank8=%d",bank8))bank8=0;
    end
`else
    localparam logic [2:0] policy8=4, bank8=1;
`endif
    wire [19:0] even_budget={6'd0,balance};
    wire [19:0] eighth=even_budget>>3;
    wire [19:0] relaxed=even_budget+eighth;
    wire [19:0] tight=even_budget-eighth;
    wire anchor8=age[1:0]==1;
    wire [19:0] allowance8=left<=3 ? even_budget :
         policy8==7 ? (price>=28 ? relaxed : even_budget) :
         policy8==1 ? even_budget :
         policy8==2 ? (anchor8 ? even_budget+(even_budget>>2) : even_budget-(even_budget>>4)) :
         policy8==3 ? (age<8 ? relaxed : even_budget) :
         policy8==4 ? (price>=28 ? relaxed : price>=10 ? even_budget : tight) :
         policy8==5 ? (price<10 && left>6 ? tight : even_budget) :
         policy8==6 ? (age<=5 ? even_budget+(even_budget>>2) : left<7 ? even_budget : tight) :
         (left<=6 ? even_budget : price>40 ? relaxed : price<10 ? tight : even_budget);
    wire [2:0] smooth_bank=prior_price<4 ? 0 : prior_price<7 ? 2 :
                            prior_price<11 ? 3 : prior_price<16 ? 4 : prior_price<23 ? 6 : 7;
    // Price feedback with two extra fine steps for underfilled GOPs.
    wire [2:0] budget_bank=prior_price<6 ? 0 : prior_price<8 ? 1 :
                         prior_price<10 ? 2 : prior_price<14 ? 3 :
                         prior_price<19 ? 4 : prior_price<24 ? 5 : 6;
    wire [2:0] q8=bank8==6 ? budget_bank : bank8==1 ? smooth_bank :
        bank8==2 ? (anchor8 ? 2 : prior_price<5 ? 1 : prior_price<10 ? 4 : 7) :
        bank8==3 ? (prior_price<4 ? 0 : prior_price<12 ? 3 : 7) :
        bank8==4 ? (prior_price<3 ? 0 : prior_price<6 ? 3 : prior_price<9 ? 5 : 7) :
        bank8==5 ? (prior_price<5 ? 0 : prior_price<13 ? 2 : 4) :
        (age[0] ? 2 : 6);
    // Only the soft allowance changes. The old hard queue and
    // remaining-frame floor checks still run on each actual packet.
    wire [19:0] allowance32=quiet32 && left>3 ? even_budget+(even_budget>>2) : allowance8;
    wire decision13=unsafe || (tile_key ? final_cost>16'(key_limit) :
            surplus34 ? total_cost>even_budget+(even_budget>>1) :
            policy8!=0 ? total_cost>allowance32 :
            allocation==0 ? total_cost>allowed :
            allocation==1 ? total_cost>share :
            allocation==2 ? (left>6 && total_cost>share+(share>>3)) || (left<=6 && total_cost>share) :
            (left>12 && total_cost>share+(share>>2)) || (left<=12 && total_cost>share));
    always_ff @(posedge clk)if(phase==COMPARE)over<=decision13;
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && phase==CHOOSE)assert(over==decision13);
`endif
    wire improve = !over && (measured_gain > kept_gain ||
                    (measured_gain == kept_gain && final_cost < kept_cost));
    wire [7:0] next_lo = over ? price_index+1'b1 : lo;
    wire [7:0] next_hi = over ? hi : price_index;
    wire [7:0] midpoint = 8'(({1'b0,next_lo}+{1'b0,next_hi})>>1);
    assign stage_reset = reset || phase == LOAD || phase == FAULT || phase == RESTART || phase == SCORE || phase == COMPARE || phase == CHOOSE;
    always_ff @(posedge clk) begin
        if (stage_reset) size <= 0;
        else if (raw_valid && raw_ready) size <= size+1'b1;
        if (reset || phase == LOAD) begin
            key_pass <= 0;
            key_accept <= 0;
            probe <= 0;
            reserved42<='1;spent42<=0;accepted42<=0;
            kept_gain <= 0;
            kept_dz <= 255;
            kept_alt <= 0;
            kept_cost <= 65535;
            lo <= 0; hi <= 63; price_index <= 31;
            sizing9<=tile_key && key9!=0 && RATE_CONTROL;
            key_measure<=0;
            deadzone<=!RATE_CONTROL ? 8'(DEADZONE) : tile_key && key9!=0 ? probe_price9 : 8'd31;
        end else if (phase == CHOOSE) begin
            if(sizing9) begin
                sizing9<=0;
                key_measure<=final_cost;
                deadzone<=31;
            end else if(tile_key) begin
                // Six bounded probes. Replay the least expensive suppression
                // that actually fit, even if the cost curve is non-monotone.
                if(!over && deadzone<kept_dz) kept_dz<=deadzone;
                lo<=next_lo;hi<=next_hi;price_index<=midpoint;
                if(next_lo==next_hi) begin
                    key_accept<=1;
                    deadzone<=(!over && deadzone<kept_dz) ? deadzone : kept_dz;
                end else deadzone<=price_of(midpoint);
            end else if(ninth42) begin
                spent42<=1;
                accepted42<=improve && final_cost<=kept_cost+16'(cap42[4:0]);
            end else begin
            if (improve) begin
                reserved42<=best_pair42;
                kept_gain <= measured_gain;
                kept_dz <= deadzone;
                kept_alt <= probing;
                kept_cost <= final_cost;
            end
            if (!probing) begin
                lo <= next_lo;
                hi <= next_hi;
                price_index <= midpoint;
                deadzone <= price_of(midpoint);
                if (!tile_key && next_lo==next_hi) probe<=1;
            end else if (probe==1) begin
                probe<=2;
                deadzone<=fine34 ? (over ? deadzone+1'b1 : deadzone-1'b1) :
                          over ? (deadzone>=253 ? 255 : deadzone+2) :
                                 (deadzone<=1 ? 0 : deadzone-2);
            end else begin
                probe<=3;
                deadzone<=improve ? deadzone : kept_dz;
            end
        end
            end
    end
    av2_channel ledger(.clk,.cap34,.load34,.session,.commit(done && !tile_error),.rate,.slots,.bytes(cost),
         .balance,.age(frame_no),.queued,.room,.failed(violated));
    assign price_used=deadzone;
    assign committed_bytes=cost;
`ifndef SYNTHESIS
    logic [15:0] checked42;
    always @(posedge clk)begin
        if(phase==CHOOSE && ninth42)checked42<=final_cost;
        if(!reset && done && !tile_key && !tile_error)begin
            $fdisplay(32'h80000002,"SLOT42 %0d %0d %0d %0d %0d %0d %0d %0d %0d",frame_no,deadzone,kept_alt,kept_cost,spent42?checked42:16'd0,cost,accepted42,reserved42[8:0],reserved42[17:9]);
            if(kept_cost!=16'hffff)assert(cost==(accepted42 ? checked42:kept_cost));
        end
    end
`endif
    always_comb left=5'd30-frame_no;
    always_ff @(posedge clk) begin
        if (clear) begin
            phase <= LOAD;
            pending <= 0; sub <= 0; sx <= 0; sy <= 0;
            age <= reset ? frame_no : tile_error || age == GH'(GOP-1) ? 0 : age+1'b1;
        end else begin
            if (advance) pending <= fetch;
            if (fetch) begin
                neutral <= padded;
                sub <= sub+1'b1;
                if (&sub) begin
                    sx <= sx == 4'(WIDTH/64-1) ? 0 : sx+1'b1;
                    if (sx == 4'(WIDTH/64-1)) sy <= sy+1'b1;
                end
                if (final_block) phase <= DRAIN;
            end
            if ((take && last_word) || phase == RESTART) phase <= READ_BLOCKS;
            if (trial && (end_pass || reject_pass)) begin
                phase <= SCORE;
                pending <= 0; sub <= 0; sx <= 0; sy <= 0;
            end
            if (phase == SCORE) phase <= COMPARE;
            if (phase == COMPARE) phase <= CHOOSE;
            if (phase == CHOOSE) phase <= RESTART;
            if ((take && last_word != in_last) || (raw_error && !trial)) phase <= FAULT;
        end
    end

    wire [32:0] levels;
    wire levels_valid, levels_ready;
    wire [431:0] yac;
    // After an inserted intra the previous block ages are uninformative.

    always_ff @(posedge clk) begin
        if(session || frame_no==0)refreshed33<=0;
        else if(refresh33)refreshed33<=1;
    end
    av2_ac_predict #(.WIDTH(WIDTH),.HEIGHT(HEIGHT),.KEY_FLOOR(KEY_FLOOR)) predict (.permit42,.reserved42,.best_pair42,.cap42,.mv_write,.mv_addr,.mv_data,.half34(half_inter34 && alternate),.refreshed33,
        .scan13,.coeff13,.dump,.dump_y,.dump_uv,.ref_load,.ref_addr,.ref_y,.ref_color,.rec_valid,.rec_ord,.rec_col,.rec_row,.rec_pair,.rec_uv_valid,.rec_color,
        .source_energy,.moment,.uv_ac,.quant_step,.reciprocal,.alternate,.trial_gain,
        .clk, .reset(stage_reset), .key(tile_key), .deadzone, .trial(dry_inter), .key_pass, .refresh_phase(age), .reference, .read_block, .read_row(beat[5:2]), .row_start(read_fire && beat[1:0]==0), .ysum, .amplitudes, .ac, .yac, .block_valid(pending && dct_done), .block_ready, .filtered,.filter_wr,.filter_idx,.filter_values,.final_key(!trial), .means,
        .levels_valid, .levels_ready, .levels
    );
    wire syn_valid, syn_ready, merge_sb;
    wire [32:0] syn_levels;
    wire [431:0] syn_ac;
    av2_superblock queue (
        .clk, .reset(stage_reset), .key(tile_key),
        .in_valid(levels_valid), .in_ready(levels_ready), .in_data({uv_ac,yac,levels}),
        .out_valid(syn_valid), .out_ready(syn_ready), .out_data({syn_uv,syn_ac,syn_levels}), .merge_sb
    );
    av2_syntax #(.ADAPTIVE(1), .AC(1), .BURST(0), .WIDTH(WIDTH),.HEIGHT(HEIGHT)) syntax (
        .save_context(!trial && !tile_key), .decay(take && luma && wr < 256), .decay_row(wr[7:0]),
        .mv_write,.mv_addr,.mv_data,

        .clk, .reset(stage_reset), .key(tile_key), .levels_valid(syn_valid), .levels_ready(syn_ready), .levels(syn_levels), .yac(syn_ac),.uac({96'd0,syn_uv[15:0]}),.vac({96'd0,syn_uv[31:16]}),
        .tile_valid(raw_valid), .tile_last(raw_last), .tile_error(raw_error),
        .tile_ready(raw_ready), .tile_data(raw_byte),
        .merge_sb, .merged(), .frozen_length()
    );
    assign tile_error = phase == FAULT;
    wire allow_final = !raw_last || filtered;
    assign tile_valid = !reset && ((raw_valid && !trial && allow_final) || tile_error);
    assign tile_last = raw_last || tile_error;
    assign tile_data = tile_error ? 0 : raw_byte;
    assign raw_ready = (trial || (tile_ready && allow_final)) && !tile_error;
    mv_interp fx(.clk,.reset(fx_reset),.in_valid(fx_active),.first(fx_first),
      .in_ready(),.samples(fx_samples),.phase_x(fx_x),.phase_y(fx_y),
      .out_valid(fx_valid),.out_ready(1'b1),.pixels(fx_pixels));
endmodule
