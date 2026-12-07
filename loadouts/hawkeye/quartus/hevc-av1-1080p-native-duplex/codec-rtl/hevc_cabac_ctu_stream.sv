// Restricted Main 4:2:0 spatially flat reconstruction after slice header validation.
// An input job owns the byte stream through s_last. A rejected job drains its
// remaining bytes before completion. No surface sample is emitted on rejection.
module hevc_cabac_ctu_stream #(
    parameter int WIDTH = 32,
    parameter int HEIGHT = 32,
    parameter int PIXELS_PER_BEAT=1, // 1, 4, or 8; lowest address in bits 7:0
    parameter bit SPATIAL_CTU=0,
    parameter bit INTEGER_MOTION=0,
    parameter bit VERTICAL_MOTION=0,
    parameter bit MIN_CU8_PROBE=0,
    localparam int LUMA_SAMPLES = WIDTH*HEIGHT,
    localparam int FRAME_SAMPLES = LUMA_SAMPLES*3/2,
    localparam int CTUS_PER_ROW = WIDTH/32,
    localparam int CTUS = CTUS_PER_ROW*((HEIGHT+31)/32)
) (
    input logic clk, rst,
    input logic job_valid,
    output logic job_ready,
    input logic job_inter, job_has_ref, job_multi_merge, job_merge_suffix, job_min_cu_16, job_min_cu_8,
    input logic [5:0] job_qp,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    input logic [3:0] s_valid_bits, // always 8 for RBSP; legacy final partial word is MSB-aligned
    output logic s_ready,
    input logic [8*PIXELS_PER_BEAT-1:0] ref_sample,
    output logic [$clog2(FRAME_SAMPLES)-1:0] ref_addr,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [$clog2(FRAME_SAMPLES)-1:0] pixel_addr,
    output logic [8*PIXELS_PER_BEAT-1:0] pixel_sample,
    output logic done_valid,
    input logic done_ready,
    output logic [3:0] status,
    output logic [31:0] bin_count,
    output logic [31:0] bits_used, bytes_received
);
    `include "hevc_cabac_tables.svh"
    typedef enum logic [5:0] {IDLE, INITIAL_BITS, PART, PREV, MPM, MPM_HIGH, REM_MODE_BITS,
        CHROMA, CHROMA_MSB, CHROMA_LSB, CB, CR, LUMA, NEXT_PLANE, LAST_X, LAST_Y,
        GREATER_ONE, GREATER_TWO, COEFF_SIGN, LEVEL_PREFIX, LEVEL_SUFFIX, RECON_DC, DC_DEQUANT, DC_STORE,
        SKIP, MERGE_IDX, TERM, RENORM, FINISH_PAYLOAD, PIXELS, DONE, SPLIT_CU, EDGE_RIGHT,
        INTER_PRED, INTER_PART, INTER_MERGE, MVD_X0, MVD_Y0, MVD_X1, MV_PREFIX,
        MV_SUFFIX, MV_SIGN, MVP, ROOT_CBF, MERGE_SUFFIX, MVD_Y1, MV_COMPONENT,
        PROBE_MODE_START, PROBE_MODE_WRITE, PROBE_LAST_X, PROBE_LAST_Y,
        PROBE_AC_START, PROBE_AC_WAIT, PROBE_AC_DECODE, PROBE_RESIDUAL} state_t;
    state_t state, following;
    logic [8:0] range_v, offset_v;
    logic [7:0] reservoir;
    logic [3:0] available, init_left, bypass_left, prefix_ones;
    logic last_seen, is_inter, many_merge, negative;
    logic [2:0] residual_planes;
    logic [1:0] dc_plane;
    logic [7:0] plane_sample[3];
    logic [15:0] magnitude, suffix;
    localparam int CTU_BITS = CTUS > 1 ? $clog2(CTUS) : 1;
    logic [CTU_BITS-1:0] ctu_index;
    localparam int CTU_X_BITS=CTUS_PER_ROW>1 ? $clog2(CTUS_PER_ROW) : 1;
    logic [CTU_X_BITS-1:0] ctu_x;
    logic min_cu_16, right_cu, partial_row, next_partial;
    logic min_cu_8, probe_nxn;
    logic [1:0] probe_depth, probe_index;
    logic [3:0] probe_prev;
    logic [5:0] probe_modes[4];
    logic [1:0] probe_last_x, probe_last_y;
    logic [2:0] probe_cbf;
    logic probe_ac_req, probe_ac_bypass, probe_ac_done, probe_ac_invalid;
    logic [3:0] probe_ac_context;
    logic [255:0] probe_levels;
    wire probe_last_mode=!probe_nxn || probe_index==3;
    state_t cu_end, first_bin, next_ctu_bin;
    assign partial_row = HEIGHT%32==16 && min_cu_16 && int'(ctu_index)>=CTUS-CTUS_PER_ROW;
    assign next_partial = HEIGHT%32==16 && min_cu_16 && int'(ctu_index)>=CTUS-CTUS_PER_ROW-1;
    // An SPS with min-CU 16 codes a split bin for a fully visible CTU. In its
    // bottom half-height row the split is inferred, then two 16x16 CUs follow.
    assign first_bin = min_cu_16 || min_cu_8 ? SPLIT_CU : (is_inter ? SKIP : PART);
    assign next_ctu_bin = min_cu_16 && !next_partial ? SPLIT_CU : (is_inter ? SKIP : PART);
    assign cu_end = partial_row && !right_cu ? EDGE_RIGHT : TERM;
    typedef enum logic [5:0] {C_PART,C_PREV,C_CHROMA,C_CBF_C,C_CBF_Y,C_X_Y,C_Y_Y,
        C_X_C,C_Y_C,C_ONE_Y,C_TWO_Y,C_ONE_C,C_TWO_C,C_SKIP0,C_SKIP1,C_SKIP2,C_MERGE,C_SPLIT,C_IPRED,C_IPART,C_IMERGE,C_MVD0,C_MVD1,C_MVP,C_ROOT,
        C_PROBE_CBF_DEPTH1, C_PROBE_X0, C_PROBE_X1, C_PROBE_X2, C_PROBE_Y0, C_PROBE_Y1, C_PROBE_Y2,
        C_PROBE_SIG0, C_PROBE_SIG1, C_PROBE_SIG2, C_PROBE_SIG3, C_PROBE_SIG4,
        C_PROBE_SIG5, C_PROBE_SIG6, C_PROBE_SIG7, C_PROBE_SIG8,
        C_PROBE_GT1_0, C_PROBE_GT1_1, C_PROBE_GT1_2, C_PROBE_GT1_3, C_PROBE_GT2} ctx_id_t;
    localparam int INITS[46] = '{184,184,63,94,141,111,111,108,108,92,138,179,152,197,185,201,122,139,149,154,110,140,198,168,79,
                                111,110,110,124,110,110,124,111,111,125,110,110,94,124,108,124,140,92,137,138,138};
    logic [6:0] contexts[46];
    ctx_id_t ctx_id;
    localparam int SPLIT_INTER_INIT = 107;
    localparam int SPLIT_INTRA_INIT = INITS[C_SPLIT];
    // The two split seeds map to slopes -15 and -5. Keep this product
    // ahead of the context-bank write and let the existing offset bit
    // initialization cover the second stage.
    wire signed [10:0] split_qp = $signed({5'd0, job_qp});
    wire signed [10:0] split_intra_product = -((split_qp <<< 2) + split_qp);
    wire signed [10:0] split_inter_product = split_qp - (split_qp <<< 4);
    logic signed [10:0] split_init_product;

    localparam int INV_SCALE[6] = '{40,45,51,57,64,72};
    localparam int CHROMA_QP_30_42[13] = '{29,30,31,32,33,33,34,34,35,35,36,36,37};

    // Static QP tables. Division and remainder in this generate block use only
    // elaboration-time constants; the live QP signal is a small lookup address.
    wire [13:0] luma_factor[52], chroma_factor[52];
    for (genvar i=0; i<52; i++) begin : quant_table
        localparam int CQ=(i<30) ? i : ((i>42) ? i-6 : CHROMA_QP_30_42[i<30 || i>42 ? 0 : i-30]);
        assign luma_factor[i]=14'(INV_SCALE[i%6] << (i/6));
        assign chroma_factor[i]=14'(INV_SCALE[CQ%6] << (CQ/6));
    end
    logic [13:0] luma_scale, chroma_scale;
    logic [25:0] dc_product;
    logic signed [15:0] dequant_dc;
    function automatic logic signed [15:0] inverse_scale(input logic [25:0] product,
                                                         input logic neg, input logic chroma);
        logic signed [26:0] value;
        value=$signed({1'b0,product});
        if (neg) value=-value;
        value=chroma ? ((value+27'sd4) >>> 3) : ((value+27'sd8) >>> 4);
        if(value>32767) return 16'sh7fff;
        if(value< -32768) return 16'sh8000;
        return value[15:0];
    endfunction
    function automatic logic [7:0] reconstruct_dc(input logic signed [15:0] dc, input logic [7:0] prediction=128);
        logic signed [16:0] sample_value;
        // The two inverse DC passes are floor((floor((dc+1)/2)+32)/64).
        // Their single combined rounding is exact for positive and negative dc.
        sample_value=$signed({9'd0,prediction}) + ((17'(dc)+17'sd65) >>> 7);
        if(sample_value<0) return 0;
        if(sample_value>255) return 255;
        return sample_value[7:0];
    endfunction

    function automatic logic [6:0] encode_initial_context(input int init_value, input int product);
        int bias, pre;
        bias = (init_value%16)*8-16;
        pre = (product >>> 4) + bias;
        if (pre < 1) pre = 1;
        if (pre > 126) pre = 126;
        if (pre >= 64) return {6'(pre-64),1'b1};
        return {6'(63-pre),1'b0};
    endfunction

    function automatic logic [6:0] init_context(input int init_value, input logic [5:0] quantizer);
        int slope;
        slope = (init_value/16)*5-45;
        return encode_initial_context(init_value,slope*int'(quantizer));
    endfunction

    logic [6:0] ctx, ctx_after;
    logic [7:0] lps;
    logic [8:0] mps_range;
    logic decoded, is_lps, bypass_bit, bypass_state, need_bit;
    logic [9:0] bypass_offset;
    wire [13:0] selected_dc_scale = dc_plane==0 ? luma_scale : chroma_scale;
    state_t fetch_state;
    ctx_id_t fetch_id;
    logic fetch_chroma, byte_fault;
    logic [6:0] fetch_context;
    // Every regular bin is preceded by initialization, renormalization, a
    // bypass bin, or a plane/edge transition. Read its adaptive context and
    // range during that existing slot; the arithmetic sees registered inputs.
    wire moving=INTEGER_MOTION && is_inter && !min_cu_16;
    typedef struct packed {
        logic signed [10:0] y;
        logic signed [10:0] x;
    } motion_vector_t;
    motion_vector_t mv, left_mv, corner_mv, above_mv[CTUS_PER_ROW], mvd;
    logic left_skip, skip_row[CTUS_PER_ROW], current_skip;
    logic mvd_has_x, mvd_has_y, mvd_large_x, mvd_large_y, mvd_axis_y;
    logic [9:0] mvd_abs, mvd_prefix_base, mvd_suffix;
    logic [3:0] mvd_order, mvd_bits;
    wire has_left=ctu_x!=0;
    wire has_above=int'(ctu_index)>=CTUS_PER_ROW;
    wire has_upper_right=has_above && int'(ctu_x)<CTUS_PER_ROW-1;
    wire [CTU_X_BITS-1:0] right_column=has_upper_right ? ctu_x+1'b1 : ctu_x;
    wire motion_vector_t merge_zero=has_left ? left_mv : (has_above ? above_mv[ctu_x] : '0);
    // For a full 2Nx2N CTU, below-left is unavailable in raster order.
    // AMVP uses A1 then B0/B1 with identical L0 reference. Suppress duplicates.
    logic merge_has_suffix;
    wire motion_vector_t merge_one=
        has_left && has_above && above_mv[ctu_x]!=left_mv ? above_mv[ctu_x] :
        has_upper_right && above_mv[right_column]!=above_mv[ctu_x] ? above_mv[right_column] :
        has_left && has_above && corner_mv!=left_mv && corner_mv!=above_mv[ctu_x] ? corner_mv : '0;
    wire motion_vector_t amvp_above=has_upper_right ? above_mv[right_column] : above_mv[ctu_x];
    wire motion_vector_t amvp_first=has_left ? left_mv : (has_above ? amvp_above : '0);
    wire motion_vector_t amvp_second=has_left && has_above && left_mv!=amvp_above ? amvp_above : '0;
    wire motion_vector_t selected_mvp=decoded ? amvp_second : amvp_first;
    wire signed [10:0] signed_mvd=bypass_bit ? -$signed({1'b0,mvd_abs}) : $signed({1'b0,mvd_abs});
    wire signed [11:0] final_x=12'($signed(selected_mvp.x))+12'($signed(mvd.x));
    wire signed [11:0] final_y=12'($signed(selected_mvp.y))+12'($signed(mvd.y));
    wire [1:0] skip_neighbours={1'b0,has_left && left_skip}+{1'b0,has_above && skip_row[ctu_x]};
    always_comb begin
        fetch_chroma=dc_plane!=0;
        case (state)
            INITIAL_BITS: fetch_state=first_bin;
            RENORM: fetch_state=following;
            MPM, MPM_HIGH, REM_MODE_BITS: fetch_state=CHROMA;
            PROBE_MODE_WRITE: fetch_state=CHROMA;
            PROBE_AC_WAIT: fetch_state=PROBE_AC_DECODE;
            CHROMA_LSB: fetch_state=CB;
            MV_SIGN: fetch_state=MVP;
            NEXT_PLANE: begin fetch_state=LAST_X; fetch_chroma=!residual_planes[0]; end
            EDGE_RIGHT: fetch_state=is_inter ? SKIP : PART;
            default: fetch_state=MERGE_IDX;
        endcase
        case (fetch_state)
            INTER_PRED: fetch_id=C_IPRED;
            INTER_PART: fetch_id=C_IPART;
            INTER_MERGE: fetch_id=C_IMERGE;
            MVD_X0,MVD_Y0: fetch_id=C_MVD0;
            MVD_X1,MVD_Y1: fetch_id=C_MVD1;
            MVP: fetch_id=C_MVP;
            ROOT_CBF: fetch_id=C_ROOT;
            SPLIT_CU: fetch_id=C_SPLIT;
            PART: fetch_id=C_PART;
            PREV: fetch_id=C_PREV;
            CHROMA: fetch_id=C_CHROMA;
            CB, CR: fetch_id=C_CBF_C;
            LUMA: fetch_id=min_cu_8 && probe_nxn ? C_PROBE_CBF_DEPTH1 : C_CBF_Y;
            PROBE_LAST_X: fetch_id=ctx_id_t'(C_PROBE_X0+{4'b0,probe_last_x});
            PROBE_LAST_Y: fetch_id=ctx_id_t'(C_PROBE_Y0+{4'b0,probe_last_y});
            PROBE_AC_DECODE: fetch_id=ctx_id_t'(C_PROBE_SIG0+{2'b0,probe_ac_context});
            LAST_X: fetch_id=!fetch_chroma ? C_X_Y : C_X_C;
            LAST_Y: fetch_id=!fetch_chroma ? C_Y_Y : C_Y_C;
            GREATER_ONE: fetch_id=!fetch_chroma ? C_ONE_Y : C_ONE_C;
            GREATER_TWO: fetch_id=!fetch_chroma ? C_TWO_Y : C_TWO_C;
            SKIP: begin
                // Admitted P pictures use skip in every previous CU, so the
                // left/upper skip flags equal their raster availability.
                if(moving) fetch_id=skip_neighbours==2 ? C_SKIP2 : (skip_neighbours==1 ? C_SKIP1 : C_SKIP0);
                else if(int'(ctu_index) >= CTUS_PER_ROW && (ctu_x!=0 || right_cu || state==EDGE_RIGHT)) fetch_id=C_SKIP2;
                else if(ctu_index!=0) fetch_id=C_SKIP1;
                else fetch_id=C_SKIP0;
            end
            default: fetch_id=C_MERGE;
        endcase
        fetch_context=contexts[fetch_id];
    end
    always_ff @(posedge clk) begin
        ctx_id <= fetch_id;
        ctx <= fetch_context;
        lps <= RANGE_LPS[fetch_context[6:1]][{~range_v[7:6],3'b000} +: 8];
    end

    always_comb begin
        mps_range = range_v - {1'b0,lps};
        is_lps = offset_v >= mps_range;
        decoded = ctx[0] ^ is_lps;
        if (is_lps) ctx_after = {NEXT_LPS[ctx[6:1]],ctx[0] ^ (ctx[6:1] == 0)};
        else ctx_after = {ctx[6:1] < 62 ? ctx[6:1] + 6'd1 : ctx[6:1],ctx[0]};
        bypass_offset = {offset_v,reservoir[7]};
        bypass_bit = bypass_offset >= {1'b0,range_v};
        bypass_state = state inside {MPM,MPM_HIGH,REM_MODE_BITS,CHROMA_MSB,CHROMA_LSB,
                                     COEFF_SIGN,LEVEL_PREFIX,LEVEL_SUFFIX,MV_PREFIX,MV_SUFFIX,MV_SIGN,MERGE_SUFFIX} ||
                       (state==PROBE_AC_DECODE && probe_ac_bypass);
        need_bit = state == INITIAL_BITS || (state == RENORM && range_v < 256) || bypass_state;
    end

    assign job_ready = state == IDLE && !rst;
    assign s_ready = !rst && !last_seen && (state == FINISH_PAYLOAD ||
                     (available == 0 && state != IDLE && state != DONE && state != PIXELS));
    assign pixel_valid = state == PIXELS;
    logic [7:0] intra_sample;
    assign pixel_sample = is_inter ? motion_samples : {PIXELS_PER_BEAT{spatial ? map_sample : intra_sample}};
    assign intra_sample = plane_sample[int'(pixel_addr) < LUMA_SAMPLES ? 0 : (int'(pixel_addr) < LUMA_SAMPLES*5/4 ? 1 : 2)];
    wire spatial=SPATIAL_CTU && !min_cu_16 && !is_inter;
    logic [5:0] luma_mode, previous_mode, chroma_mode;
    if(MIN_CU8_PROBE) begin : first_luma_transform
        wire [1:0] scan=luma_mode>=22 && luma_mode<=30 ? 2'd1 :
                        (luma_mode>=6 && luma_mode<=14 ? 2'd2 : 2'd0);
        hevc_coeff4_luma coefficients4(
            .clk,.rst,.start(state==PROBE_AC_START),.last_x(probe_last_x),.last_y(probe_last_y),.scan,
            .bin_request(probe_ac_req),.bin_bypass(probe_ac_bypass),.context_offset(probe_ac_context),
            .bin_valid(state==PROBE_AC_DECODE && (!probe_ac_bypass || available!=0)),
            .bin_value(probe_ac_bypass ? bypass_bit : decoded),.done(probe_ac_done),.invalid(probe_ac_invalid),
            .levels(probe_levels));
    end else begin
        assign probe_ac_req=0;
        assign probe_ac_bypass=0;
        assign probe_ac_context=0;
        assign probe_ac_done=0;
        assign probe_ac_invalid=0;
        assign probe_levels='0;
    end
    logic [4:0] remaining_mode;
    logic chroma_high;
    wire [5:0] left_mode=ctu_x==0 ? 6'd1 : previous_mode;
    // The above PU starts in a different CTB row, so its MPM candidate is DC.
    wire [5:0] mpm0=left_mode>1 ? left_mode : 6'd0;
    wire [5:0] mpm2=left_mode>1 ? 6'd0 : 6'd26;
    wire [5:0] remaining_base={1'b0,remaining_mode[3:0],bypass_bit}+6'd2;
    wire [5:0] excluded=left_mode>1 ? left_mode : 6'd26;
    // The first CU is at the picture origin. In NxN mode, only already
    // decoded prediction units within this CU can supply mode candidates.
    wire [5:0] probe_left=probe_index[0] ? probe_modes[probe_index-1'b1] : 6'd1;
    wire [5:0] probe_above=probe_index[1] ? probe_modes[{1'b0,probe_index[0]}] : 6'd1;
    logic [5:0] probe_mpm[3];
    logic [5:0] probe_remaining;
    always_comb begin
        logic [5:0] low, middle, high;
        if(probe_left==probe_above) begin
            if(probe_left<2) begin
                probe_mpm[0]=0;
                probe_mpm[1]=1;
                probe_mpm[2]=26;
            end else begin
                probe_mpm[0]=probe_left;
                probe_mpm[1]=6'(5'(probe_left-6'd3))+6'd2;
                probe_mpm[2]=6'(5'(probe_left-6'd1))+6'd2;
            end
        end else begin
            probe_mpm[0]=probe_left;
            probe_mpm[1]=probe_above;
            probe_mpm[2]=probe_left!=0 && probe_above!=0 ? 6'd0 :
                         (probe_left!=1 && probe_above!=1 ? 6'd1 : 6'd26);
        end
        low=probe_mpm[0]<probe_mpm[1] ? probe_mpm[0] : probe_mpm[1];
        high=probe_mpm[0]<probe_mpm[1] ? probe_mpm[1] : probe_mpm[0];
        middle=probe_mpm[2]<low ? low : (probe_mpm[2]>high ? high : probe_mpm[2]);
        if(probe_mpm[2]<low) low=probe_mpm[2];
        if(probe_mpm[2]>high) high=probe_mpm[2];
        probe_remaining={1'b0,remaining_mode[3:0],bypass_bit};
        if(probe_remaining>=low) probe_remaining=probe_remaining+1'b1;
        if(probe_remaining>=middle) probe_remaining=probe_remaining+1'b1;
        if(probe_remaining>=high) probe_remaining=probe_remaining+1'b1;
    end
    logic [5:0] explicit_chroma;
    always_comb begin
        case({chroma_high,bypass_bit})
            0: explicit_chroma=0;
            1: explicit_chroma=26;
            2: explicit_chroma=10;
            default: explicit_chroma=1;
        endcase
    end
    logic [23:0] map_prediction;
    logic map_supported;
    logic [7:0] map_sample;
    logic [23:0] map_tuple;
    logic [$clog2(WIDTH)-1:0] map_x;
    logic map_chroma;
    logic [$clog2(HEIGHT)-1:0] map_y;
    wire [23:0] next_tuple=moving ? {2'b0,mv} : {plane_sample[2],plane_sample[1],plane_sample[0]};
    logic [8*PIXELS_PER_BEAT-1:0] motion_samples;
    if(INTEGER_MOTION) begin : displaced
        logic [$clog2(FRAME_SAMPLES)-1:0] reference_row_addr;
        if(VERTICAL_MOTION) begin : vertical
            localparam int Y_BITS=$clog2(HEIGHT)+2>12 ? $clog2(HEIGHT)+2 : 12;
            localparam int ADDR_BITS=$clog2(FRAME_SAMPLES);
            wire signed [Y_BITS-1:0] delta=Y_BITS'($signed(map_tuple[21:11])) >>> (map_chroma ? 3 : 2);
            wire signed [Y_BITS-1:0] desired=Y_BITS'($signed({1'b0,map_y}))+delta;
            wire signed [Y_BITS-1:0] last_row=map_chroma ? Y_BITS'(HEIGHT/2-1) : Y_BITS'(HEIGHT-1);
            wire signed [Y_BITS-1:0] bounded=desired<0 ? '0 : (desired>last_row ? last_row : desired);
            // One constant luma-width multiply also covers half-width chroma.
            wire signed [Y_BITS-1:0] rows=bounded-Y_BITS'($signed({1'b0,map_y}));
            wire signed [ADDR_BITS:0] luma_offset=(ADDR_BITS+1)'(int'(rows)*WIDTH);
            wire signed [ADDR_BITS:0] offset=map_chroma ? (luma_offset >>> 1) : luma_offset;
            assign reference_row_addr=moving && pixel_valid ? pixel_addr+offset[ADDR_BITS-1:0] : pixel_addr;
        end else begin
            assign reference_row_addr=pixel_addr;
        end
        hevc_horizontal_reference #(.WIDTH(WIDTH),.HEIGHT(HEIGHT),.LANES(PIXELS_PER_BEAT)) reader(
            .active(moving && pixel_valid),.pixel_addr(reference_row_addr),.pixel_x(map_x),.chroma(map_chroma),
            .mv_quarter($signed(map_tuple[10:0])),.ref_addr,.ref_sample,.samples(motion_samples));
    end else begin
        assign ref_addr=pixel_addr;
        assign motion_samples=ref_sample;
    end
    if(SPATIAL_CTU || INTEGER_MOTION) begin : spatial_storage
        hevc_ctu_color_map #(.WIDTH(WIDTH),.HEIGHT(HEIGHT),.PIXELS_PER_BEAT(PIXELS_PER_BEAT)) colors(
            .clk,.begin_picture(job_ready && job_valid),.begin_ctu(spatial && state==PART),
            .store_ctu((spatial || moving) && state==TERM),.prime_output((spatial || moving) && state==FINISH_PAYLOAD),
            .consume_pixel((spatial || moving) && pixel_valid && pixel_ready),.ctu_index,.ctu_x,
            .reconstructed(next_tuple),.output_tuple(map_tuple),.sample_x(map_x),.sample_y(map_y),.sample_chroma(map_chroma),
            .luma_mode,.chroma_mode,.prediction(map_prediction),.prediction_supported(map_supported),.output_sample(map_sample));
    end else begin
        assign map_tuple='0;
        assign map_x='0;
        assign map_y='0;
        assign map_chroma=0;
        assign map_sample='0;
        assign map_supported=1;
        assign map_prediction='0;
    end
    assign done_valid = state == DONE;
    initial begin
        if (!(PIXELS_PER_BEAT inside {1,4,8,16})) $error("unsupported packed raster word");
        if (PIXELS_PER_BEAT>=8 && (INTEGER_MOTION || WIDTH%(2*PIXELS_PER_BEAT)!=0))
            $error("packed raster requires aligned rows and zero-motion reads");
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            pixel_addr <= 0;
            bin_count <= 0;
            bits_used <= 0;
            bytes_received <= 0;
            status <= 0;
            last_seen <= 0;
            available <= 0;
            byte_fault <= 0;
        end else begin
            // A malformed byte cannot reach picture storage before FINISH_PAYLOAD.
            // Register its classification at ingress to keep upstream ready logic
            // out of the arithmetic/register-enable network.
            byte_fault <= s_valid && s_ready && (s_valid_bits == 0 || s_valid_bits > 8 ||
                                                  (!s_last && s_valid_bits != 8));
            if (s_valid && s_ready) begin
                reservoir <= s_data;
                available <= s_valid_bits;
                last_seen <= s_last;
                bytes_received <= bytes_received + 1'b1;
            end
            if (need_bit && available != 0) begin
                available <= available - 1'b1;
                reservoir <= reservoir << 1;
                bits_used <= bits_used + 1'b1;
            end
            if (byte_fault) begin
                status <= 12;
                state <= FINISH_PAYLOAD;
            end else if (need_bit && available == 0) begin
                if (last_seen) begin
                    status <= 14; // decoder requested a bit past end of this slice
                    state <= FINISH_PAYLOAD;
                end
            end else begin
                case (state)
                    IDLE: if (job_valid) begin
                        status <= 0;
                        bin_count <= 0;
                        bits_used <= 0;
                        bytes_received <= 0;
                        pixel_addr <= 0;
                        last_seen <= 0;
                        available <= 0;
                        init_left <= 9;
                        luma_scale <= luma_factor[job_qp];
                        chroma_scale <= chroma_factor[job_qp];
                        is_inter <= job_inter;
                        many_merge <= job_multi_merge;
                        merge_has_suffix <= job_merge_suffix;
                        range_v <= 510;
                        offset_v <= 0;
                        residual_planes <= 0;
                        plane_sample[0] <= 128;
                        plane_sample[1] <= 128;
                        plane_sample[2] <= 128;
                        ctu_index <= 0;
                        ctu_x <= 0;
                        right_cu <= 0;
                        min_cu_16 <= job_min_cu_16;
                        min_cu_8 <= MIN_CU8_PROBE && job_min_cu_8 && !job_inter;
                        probe_nxn <= 0;
                        probe_depth <= 0;
                        probe_index <= 0;
                        probe_last_x <= 0;
                        probe_last_y <= 0;
                        probe_cbf <= 0;
                        split_init_product <= job_inter ? split_inter_product : split_intra_product;
                        for (int i=0; i<(MIN_CU8_PROBE ? 46 : (INTEGER_MOTION ? 25 : 18)); i++)
                            if (i != int'(C_SPLIT))
                                contexts[i] <= init_context(INITS[i],job_qp);
                        state <= INITIAL_BITS;
                        if (job_qp > 51 || (job_inter && !job_has_ref)) begin
                            status <= job_qp > 51 ? 12 : 13;
                            state <= FINISH_PAYLOAD;
                        end
                    end
                    INITIAL_BITS: begin
                        if (init_left == 9)
                            contexts[C_SPLIT] <= encode_initial_context(is_inter ? SPLIT_INTER_INIT : SPLIT_INTRA_INIT,
                                                                        int'(split_init_product));
                        offset_v <= {offset_v[7:0],reservoir[7]};
                        init_left <= init_left - 1'b1;
                        if (init_left == 1) begin
                            if ({offset_v[7:0],reservoir[7]} >= 510) begin
                                status <= 12;
                                state <= FINISH_PAYLOAD;
                            end else state <= first_bin;
                        end
                    end
                    SPLIT_CU, PART, PREV, CHROMA, CB, CR, LUMA, LAST_X, LAST_Y, GREATER_ONE,
                    GREATER_TWO, SKIP, MERGE_IDX, INTER_PRED, INTER_PART, INTER_MERGE,
                    MVD_X0, MVD_Y0, MVD_X1, MVD_Y1, MVP, ROOT_CBF, PROBE_LAST_X, PROBE_LAST_Y: begin
                        bin_count <= bin_count + 1'b1;
                        contexts[ctx_id] <= ctx_after;
                        if (is_lps) begin
                            range_v <= {1'b0,lps};
                            offset_v <= offset_v - mps_range;
                        end else range_v <= mps_range;
                        state <= RENORM;
                        case (state)
                            SPLIT_CU: begin
                                // Full-size non-minimum intra CU has inferred 2Nx2N.
                                following <= is_inter ? SKIP : PREV;
                                if (decoded) begin
                                    // Neither left nor above exists at the first CTU's
                                    // top-left path. Both split flags use split context 0.
                                    if(min_cu_8) begin
                                        probe_depth<=probe_depth+1'b1;
                                        following<=probe_depth==1 ? PART : SPLIT_CU;
                                    end else begin status <= 11; state <= FINISH_PAYLOAD; end
                                end
                            end
                            PART: begin
                                following <= PREV;
                                if(min_cu_8) probe_nxn<=!decoded;
                                else if (!decoded) begin status <= 1; state <= FINISH_PAYLOAD; end
                            end
                            PREV: begin
                                following <= decoded ? MPM : REM_MODE_BITS;
                                bypass_left <= 5;
                                if(min_cu_8) begin
                                    probe_prev[probe_index]<=decoded;
                                    probe_index<=probe_last_mode ? 0 : probe_index+1'b1;
                                    following<=probe_last_mode ? PROBE_MODE_START : PREV;
                                end
                            end
                            CHROMA: begin
                                following <= decoded ? CHROMA_MSB : CB;
                                chroma_mode <= luma_mode;
                            end
                            CB: begin
                                residual_planes[1]<=decoded;
                                if(min_cu_8) probe_cbf[1]<=decoded;
                                following<=CR;
                            end
                            CR: begin
                                residual_planes[2]<=decoded;
                                if(min_cu_8) probe_cbf[2]<=decoded;
                                following<=LUMA;
                            end
                            LUMA: begin
                                residual_planes[0] <= decoded;
                                following <= NEXT_PLANE;
                                if(min_cu_8) begin
                                    probe_cbf[0]<=decoded;
                                    following<=decoded && probe_nxn ? PROBE_LAST_X : PROBE_RESIDUAL;
                                end else if(spatial) begin
                                    for(int p=0;p<3;p++) plane_sample[p]<=map_prediction[p*8 +: 8];
                                    if(!map_supported) begin status<=11;state<=FINISH_PAYLOAD;end
                                end
                            end
                            LAST_X, LAST_Y: begin
                                following <= state == LAST_X ? LAST_Y : GREATER_ONE;
                                if (decoded) begin status <= 11; state <= FINISH_PAYLOAD; end
                            end
                            PROBE_LAST_X: begin
                                if(decoded) probe_last_x<=probe_last_x+1'b1;
                                following<=decoded && probe_last_x!=2 ? PROBE_LAST_X : PROBE_LAST_Y;
                            end
                            PROBE_LAST_Y: begin
                                if(decoded) probe_last_y<=probe_last_y+1'b1;
                                following<=decoded && probe_last_y!=2 ? PROBE_LAST_Y : PROBE_AC_START;
                            end
                            GREATER_ONE: begin
                                magnitude <= decoded ? 2 : 1;
                                following <= decoded ? GREATER_TWO : COEFF_SIGN;
                            end
                            GREATER_TWO: begin
                                magnitude <= decoded ? 3 : 2;
                                following <= COEFF_SIGN;
                            end
                            SKIP: begin
                                following <= many_merge ? MERGE_IDX : cu_end;
                                current_skip<=decoded;
                                mv<=merge_zero;
                                if (!decoded) begin
                                    if(moving) following<=INTER_PRED;
                                    else begin status<=8;state<=FINISH_PAYLOAD;end
                                end
                            end
                            INTER_PRED, INTER_PART, INTER_MERGE: begin
                                following<=state==INTER_PRED ? INTER_PART : state==INTER_PART ? INTER_MERGE : MVD_X0;
                                if(decoded!=(state==INTER_PART)) begin status<=8;state<=FINISH_PAYLOAD;end
                            end
                            MVD_X0: begin
                                mvd_has_x<=decoded;
                                mvd_axis_y<=0;
                                mvd<='0;
                                following<=MVD_Y0;
                            end
                            MVD_Y0: begin
                                mvd_has_y<=decoded;
                                following<=mvd_has_x ? MVD_X1 : (decoded ? MVD_Y1 : MVP);
                                if(decoded && !VERTICAL_MOTION) begin status<=8;state<=FINISH_PAYLOAD;end
                            end
                            MVD_X1: begin
                                mvd_large_x<=decoded;
                                mvd_abs<=1; mvd_order<=1; mvd_prefix_base<=2;
                                if(VERTICAL_MOTION) following<=mvd_has_y ? MVD_Y1 : MV_COMPONENT;
                                else following<=decoded ? MV_PREFIX : MV_SIGN;
                            end
                            MVD_Y1: begin
                                mvd_large_y<=decoded;
                                mvd_axis_y<=!mvd_has_x;
                                following<=MV_COMPONENT;
                            end
                            MVP: begin
                                mv<={final_y[10:0],final_x[10:0]};
                                following<=ROOT_CBF;
                                // Even integer luma displacements map to integer 4:2:0 chroma.
                                if(final_x[2:0]!=0 || final_x>512 || final_x< -512 ||
                                   (VERTICAL_MOTION && (final_y[2:0]!=0 || final_y>512 || final_y< -512)))
                                    begin status<=8;state<=FINISH_PAYLOAD;end
                            end
                            ROOT_CBF: begin
                                following<=cu_end;
                                if(decoded) begin status<=11;state<=FINISH_PAYLOAD;end
                            end
                            default: begin // MERGE_IDX
                                following <= cu_end;
                                if(decoded) begin
                                    if(moving) begin
                                        mv<=merge_one;
                                        if(merge_has_suffix) following<=MERGE_SUFFIX;
                                    end else begin status<=9;state<=FINISH_PAYLOAD;end
                                end
                            end
                        endcase
                    end
                    RENORM: begin
                        if (range_v >= 256) state <= following;
                        else begin
                            range_v <= range_v << 1;
                            offset_v <= {offset_v[7:0],reservoir[7]};
                        end
                    end
                    MPM, MPM_HIGH, REM_MODE_BITS, CHROMA_MSB, CHROMA_LSB,
                    COEFF_SIGN, LEVEL_PREFIX, LEVEL_SUFFIX, MV_PREFIX, MV_SUFFIX, MV_SIGN, MERGE_SUFFIX: begin
                        bin_count <= bin_count + 1'b1;
                        offset_v <= bypass_bit ? 9'(bypass_offset - {1'b0,range_v}) : bypass_offset[8:0];
                        case (state)
                            MERGE_SUFFIX: begin
                                state<=cu_end;
                                if(bypass_bit) begin status<=9;state<=FINISH_PAYLOAD;end
                            end
                            MV_PREFIX: begin
                                if(!bypass_bit) begin
                                    mvd_bits<=mvd_order; mvd_suffix<=0; state<=MV_SUFFIX;
                                end else if(mvd_order==9) begin status<=8;state<=FINISH_PAYLOAD;end
                                else begin
                                    mvd_prefix_base<=mvd_prefix_base+(10'd1<<mvd_order);
                                    mvd_order<=mvd_order+1'b1;
                                end
                            end
                            MV_SUFFIX: begin
                                mvd_suffix<={mvd_suffix[8:0],bypass_bit};
                                mvd_bits<=mvd_bits-1'b1;
                                if(mvd_bits==1) begin
                                    mvd_abs<=mvd_prefix_base+{mvd_suffix[8:0],bypass_bit}; state<=MV_SIGN;
                                end
                            end
                            MV_SIGN: begin
                                if(VERTICAL_MOTION && mvd_axis_y) begin
                                    mvd.y<=signed_mvd;
                                    state<=MVP;
                                end else begin
                                    mvd.x<=signed_mvd;
                                    mvd_axis_y<=1;
                                    state<=VERTICAL_MOTION && mvd_has_y ? MV_COMPONENT : MVP;
                                end
                            end
                            MPM: begin
                                state <= bypass_bit ? MPM_HIGH : (min_cu_8 ? PROBE_MODE_WRITE : CHROMA);
                                luma_mode <= min_cu_8 ? probe_mpm[0] : mpm0;
                            end
                            MPM_HIGH: begin
                                state <= min_cu_8 ? PROBE_MODE_WRITE : CHROMA;
                                luma_mode <= min_cu_8 ? probe_mpm[bypass_bit ? 2 : 1] : (bypass_bit ? mpm2 : 6'd1);
                            end
                            REM_MODE_BITS: begin
                                bypass_left <= bypass_left - 1'b1;
                                remaining_mode <= {remaining_mode[3:0],bypass_bit};
                                if (bypass_left == 1) begin
                                    luma_mode <= min_cu_8 ? probe_remaining : remaining_base+6'(remaining_base>=excluded);
                                    state <= min_cu_8 ? PROBE_MODE_WRITE : CHROMA;
                                end
                            end
                            CHROMA_MSB: begin state <= CHROMA_LSB; chroma_high<=bypass_bit; end
                            CHROMA_LSB: begin
                                state <= CB;
                                chroma_mode<=explicit_chroma==luma_mode ? 6'd34 : explicit_chroma;
                            end
                            COEFF_SIGN: begin
                                negative <= bypass_bit;
                                prefix_ones <= 0;
                                state <= magnitude == 3 ? LEVEL_PREFIX : RECON_DC;
                            end
                            LEVEL_PREFIX: begin
                                if (bypass_bit) begin
                                    if (prefix_ones == 13) begin status <= 11; state <= FINISH_PAYLOAD; end
                                    else prefix_ones <= prefix_ones + 1'b1;
                                end else if (prefix_ones < 3) begin
                                    magnitude <= 16'd3 + {12'b0,prefix_ones};
                                    state <= RECON_DC;
                                end else begin
                                    magnitude <= 16'd5 + (16'd1 << (prefix_ones-3));
                                    suffix <= 0;
                                    bypass_left <= prefix_ones-3;
                                    state <= prefix_ones == 3 ? RECON_DC : LEVEL_SUFFIX;
                                end
                            end
                            default: begin // LEVEL_SUFFIX
                                suffix <= {suffix[14:0],bypass_bit};
                                bypass_left <= bypass_left - 1'b1;
                                if (bypass_left == 1) begin
                                    magnitude <= magnitude + {suffix[14:0],bypass_bit};
                                    state <= RECON_DC;
                                end
                            end
                        endcase
                    end
                    NEXT_PLANE: begin
                        if (residual_planes == 0) state <= cu_end;
                        else if (ctu_index != 0 && !spatial) begin
                            // Later CTUs share uniform reconstructed neighbours. Any
                            // additional residual requires spatial reconstruction.
                            status <= 11; state <= FINISH_PAYLOAD;
                        end else begin
                            if (residual_planes[0]) begin dc_plane <= 0; residual_planes[0] <= 0; end
                            else if (residual_planes[1]) begin dc_plane <= 1; residual_planes[1] <= 0; end
                            else begin dc_plane <= 2; residual_planes[2] <= 0; end
                            state <= LAST_X;
                        end
                    end
                    MV_COMPONENT: begin
                        mvd_abs<=1;
                        mvd_order<=1;
                        mvd_prefix_base<=2;
                        state<=(mvd_axis_y ? mvd_large_y : mvd_large_x) ? MV_PREFIX : MV_SIGN;
                    end
                    PROBE_MODE_START: begin
                        bypass_left<=5;
                        state<=probe_prev[probe_index] ? MPM : REM_MODE_BITS;
                    end
                    PROBE_MODE_WRITE: begin
                        probe_modes[probe_index]<=luma_mode;
                        if(probe_last_mode) begin
                            if(probe_nxn) luma_mode<=probe_modes[0];
                            state<=CHROMA;
                        end else begin
                            probe_index<=probe_index+1'b1;
                            state<=PROBE_MODE_START;
                        end
                    end
                    PROBE_AC_START: state<=PROBE_AC_WAIT;
                    PROBE_AC_WAIT: begin
                        if(probe_ac_done) state<=PROBE_RESIDUAL;
                        else if(probe_ac_req) state<=PROBE_AC_DECODE;
                    end
                    PROBE_AC_DECODE: begin
                        bin_count<=bin_count+1'b1;
                        if(probe_ac_bypass) begin
                            offset_v<=bypass_bit ? 9'(bypass_offset-{1'b0,range_v}) : bypass_offset[8:0];
                            state<=PROBE_AC_WAIT;
                        end else begin
                            contexts[ctx_id]<=ctx_after;
                            if(is_lps) begin
                                range_v<={1'b0,lps};
                                offset_v<=offset_v-mps_range;
                            end else range_v<=mps_range;
                            following<=PROBE_AC_WAIT;
                            state<=RENORM;
                        end
                    end
                    PROBE_RESIDUAL: begin
                        // The checkpoint ends after the top-left luma TU.
                        // The old constant-CTU path cannot publish these pels.
                        status<=probe_ac_invalid ? 11 : 15;
                        state<=FINISH_PAYLOAD;
                    end
                    RECON_DC: begin
                        // The admitted Rice prefix bounds magnitude to 2052.
                        dc_product <= magnitude[11:0] * selected_dc_scale;
                        state <= DC_DEQUANT;
                    end
                    DC_DEQUANT: begin
                        dequant_dc <= inverse_scale(dc_product,negative,dc_plane!=0);
                        state <= DC_STORE;
                    end
                    DC_STORE: begin
                        plane_sample[dc_plane] <= reconstruct_dc(dequant_dc,spatial ? plane_sample[dc_plane] : 8'd128);
                        state <= NEXT_PLANE;
                    end
                    EDGE_RIGHT: begin
                        right_cu <= 1;
                        state <= is_inter ? SKIP : PART;
                    end
                    TERM: begin
                        previous_mode<=luma_mode;
                        if(moving) begin
                            left_skip<=current_skip;skip_row[ctu_x]<=current_skip;
                            corner_mv<=above_mv[ctu_x];left_mv<=mv;above_mv[ctu_x]<=mv;
                        end
                        bin_count <= bin_count + 1'b1;
                        if (int'(ctu_index)==CTUS-1 || offset_v >= range_v-9'd2) begin
                            if (int'(ctu_index)!=CTUS-1 || offset_v < range_v-9'd2) status <= 10;
                            state <= FINISH_PAYLOAD;
                        end else begin
                            range_v <= range_v-9'd2;
                            ctu_index <= ctu_index+1'b1;
                            ctu_x <= int'(ctu_x)==CTUS_PER_ROW-1 ? 0 : ctu_x+1'b1;
                            right_cu <= 0;
                            following <= next_ctu_bin;
                            state <= RENORM;
                        end
                    end
                    FINISH_PAYLOAD: if (last_seen) state <= status == 0 ? PIXELS : DONE;
                    PIXELS: if (pixel_ready) begin
                        if (int'(pixel_addr) == FRAME_SAMPLES-PIXELS_PER_BEAT) state <= DONE;
                        else pixel_addr <= pixel_addr + $bits(pixel_addr)'(PIXELS_PER_BEAT);
                    end
                    DONE: if (done_ready) state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end
    end
endmodule
