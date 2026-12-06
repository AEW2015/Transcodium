// Restricted Main 4:2:0 spatially flat reconstruction after slice header validation.
// An input job owns the byte stream through s_last. A rejected job drains its
// remaining bytes before completion. No surface sample is emitted on rejection.
module hevc_cabac_ctu_stream #(
    parameter int WIDTH = 32,
    parameter int HEIGHT = 32,
    parameter int PIXELS_PER_BEAT=1, // 1 or 4; lowest address in bits 7:0
    parameter bit SPATIAL_CTU=0,
    localparam int LUMA_SAMPLES = WIDTH*HEIGHT,
    localparam int FRAME_SAMPLES = LUMA_SAMPLES*3/2,
    localparam int CTUS_PER_ROW = WIDTH/32,
    localparam int CTUS = CTUS_PER_ROW*((HEIGHT+31)/32)
) (
    input logic clk, rst,
    input logic job_valid,
    output logic job_ready,
    input logic job_inter, job_has_ref, job_multi_merge, job_min_cu_16,
    input logic [5:0] job_qp,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    input logic [3:0] s_valid_bits, // always 8 for RBSP; legacy final partial word is MSB-aligned
    output logic s_ready,
    input logic [8*PIXELS_PER_BEAT-1:0] ref_sample,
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
        SKIP, MERGE_IDX, TERM, RENORM, FINISH_PAYLOAD, PIXELS, DONE, SPLIT_CU, EDGE_RIGHT} state_t;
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
    state_t cu_end, first_bin, next_ctu_bin;
    assign partial_row = HEIGHT%32==16 && min_cu_16 && int'(ctu_index)>=CTUS-CTUS_PER_ROW;
    assign next_partial = HEIGHT%32==16 && min_cu_16 && int'(ctu_index)>=CTUS-CTUS_PER_ROW-1;
    // An SPS with min-CU 16 codes a split bin for a fully visible CTU. In its
    // bottom half-height row the split is inferred, then two 16x16 CUs follow.
    assign first_bin = min_cu_16 ? SPLIT_CU : (is_inter ? SKIP : PART);
    assign next_ctu_bin = min_cu_16 && !next_partial ? SPLIT_CU : (is_inter ? SKIP : PART);
    assign cu_end = partial_row && !right_cu ? EDGE_RIGHT : TERM;
    typedef enum logic [4:0] {C_PART,C_PREV,C_CHROMA,C_CBF_C,C_CBF_Y,C_X_Y,C_Y_Y,
        C_X_C,C_Y_C,C_ONE_Y,C_TWO_Y,C_ONE_C,C_TWO_C,C_SKIP0,C_SKIP1,C_SKIP2,C_MERGE,C_SPLIT} ctx_id_t;
    localparam int INITS[18] = '{184,184,63,94,141,111,111,108,108,92,138,179,152,197,185,201,122,139};
    logic [6:0] contexts[18];
    ctx_id_t ctx_id;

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

    function automatic logic [6:0] init_context(input int init_value, input logic [5:0] quantizer);
        int slope, bias, pre;
        slope = (init_value/16)*5-45;
        bias = (init_value%16)*8-16;
        pre = ((slope*int'(quantizer)) >>> 4) + bias;
        if (pre < 1) pre = 1;
        if (pre > 126) pre = 126;
        if (pre >= 64) return {6'(pre-64),1'b1};
        return {6'(63-pre),1'b0};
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
    always_comb begin
        fetch_chroma=dc_plane!=0;
        case (state)
            INITIAL_BITS: fetch_state=first_bin;
            RENORM: fetch_state=following;
            MPM, MPM_HIGH, REM_MODE_BITS: fetch_state=CHROMA;
            CHROMA_LSB: fetch_state=CB;
            NEXT_PLANE: begin fetch_state=LAST_X; fetch_chroma=!residual_planes[0]; end
            EDGE_RIGHT: fetch_state=is_inter ? SKIP : PART;
            default: fetch_state=MERGE_IDX;
        endcase
        case (fetch_state)
            SPLIT_CU: fetch_id=C_SPLIT;
            PART: fetch_id=C_PART;
            PREV: fetch_id=C_PREV;
            CHROMA: fetch_id=C_CHROMA;
            CB, CR: fetch_id=C_CBF_C;
            LUMA: fetch_id=C_CBF_Y;
            LAST_X: fetch_id=!fetch_chroma ? C_X_Y : C_X_C;
            LAST_Y: fetch_id=!fetch_chroma ? C_Y_Y : C_Y_C;
            GREATER_ONE: fetch_id=!fetch_chroma ? C_ONE_Y : C_ONE_C;
            GREATER_TWO: fetch_id=!fetch_chroma ? C_TWO_Y : C_TWO_C;
            SKIP: begin
                // Admitted P pictures use skip in every previous CU, so the
                // left/upper skip flags equal their raster availability.
                if(int'(ctu_index) >= CTUS_PER_ROW && (ctu_x!=0 || right_cu || state==EDGE_RIGHT)) fetch_id=C_SKIP2;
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
                                     COEFF_SIGN,LEVEL_PREFIX,LEVEL_SUFFIX};
        need_bit = state == INITIAL_BITS || (state == RENORM && range_v < 256) || bypass_state;
    end

    assign job_ready = state == IDLE && !rst;
    assign s_ready = !rst && !last_seen && (state == FINISH_PAYLOAD ||
                     (available == 0 && state != IDLE && state != DONE && state != PIXELS));
    assign pixel_valid = state == PIXELS;
    logic [7:0] intra_sample;
    assign pixel_sample = is_inter ? ref_sample : {PIXELS_PER_BEAT{spatial ? map_sample : intra_sample}};
    assign intra_sample = plane_sample[int'(pixel_addr) < LUMA_SAMPLES ? 0 : (int'(pixel_addr) < LUMA_SAMPLES*5/4 ? 1 : 2)];
    wire spatial=SPATIAL_CTU && !min_cu_16 && !is_inter;
    logic [5:0] luma_mode, previous_mode, chroma_mode;
    logic [4:0] remaining_mode;
    logic chroma_high;
    wire [5:0] left_mode=ctu_x==0 ? 6'd1 : previous_mode;
    // The above PU starts in a different CTB row, so its MPM candidate is DC.
    wire [5:0] mpm0=left_mode>1 ? left_mode : 6'd0;
    wire [5:0] mpm2=left_mode>1 ? 6'd0 : 6'd26;
    wire [5:0] remaining_base={1'b0,remaining_mode[3:0],bypass_bit}+6'd2;
    wire [5:0] excluded=left_mode>1 ? left_mode : 6'd26;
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
    if(SPATIAL_CTU) begin : spatial_storage
        hevc_ctu_color_map #(.WIDTH(WIDTH),.HEIGHT(HEIGHT),.PIXELS_PER_BEAT(PIXELS_PER_BEAT)) colors(
            .clk,.begin_picture(job_ready && job_valid),.begin_ctu(spatial && state==PART),
            .store_ctu(spatial && state==TERM),.prime_output(spatial && state==FINISH_PAYLOAD),
            .consume_pixel(spatial && pixel_valid && pixel_ready),.ctu_index,.ctu_x,
            .reconstructed({plane_sample[2],plane_sample[1],plane_sample[0]}),
            .luma_mode,.chroma_mode,.prediction(map_prediction),.prediction_supported(map_supported),.output_sample(map_sample));
    end else begin
        assign map_sample='0;
        assign map_supported=1;
        assign map_prediction='0;
    end
    assign done_valid = state == DONE;
    initial begin
        if (!(PIXELS_PER_BEAT inside {1,4})) $error("PIXELS_PER_BEAT must be 1 or 4");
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
                        for (int i=0; i<18; i++)
                            contexts[i] <= init_context((i==int'(C_SPLIT) && job_inter) ? 107 : INITS[i],job_qp);
                        state <= INITIAL_BITS;
                        if (job_qp > 51 || (job_inter && !job_has_ref)) begin
                            status <= job_qp > 51 ? 12 : 13;
                            state <= FINISH_PAYLOAD;
                        end
                    end
                    INITIAL_BITS: begin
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
                    GREATER_TWO, SKIP, MERGE_IDX: begin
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
                                if (decoded) begin status <= 11; state <= FINISH_PAYLOAD; end
                            end
                            PART: begin
                                following <= PREV;
                                if (!decoded) begin status <= 1; state <= FINISH_PAYLOAD; end
                            end
                            PREV: begin
                                following <= decoded ? MPM : REM_MODE_BITS;
                                bypass_left <= 5;
                            end
                            CHROMA: begin
                                following <= decoded ? CHROMA_MSB : CB;
                                chroma_mode <= luma_mode;
                            end
                            CB: begin residual_planes[1] <= decoded; following <= CR; end
                            CR: begin residual_planes[2] <= decoded; following <= LUMA; end
                            LUMA: begin
                                residual_planes[0] <= decoded;
                                following <= NEXT_PLANE;
                                if(spatial) begin
                                    for(int p=0;p<3;p++) plane_sample[p]<=map_prediction[p*8 +: 8];
                                    if(!map_supported) begin status<=11;state<=FINISH_PAYLOAD;end
                                end
                            end
                            LAST_X, LAST_Y: begin
                                following <= state == LAST_X ? LAST_Y : GREATER_ONE;
                                if (decoded) begin status <= 11; state <= FINISH_PAYLOAD; end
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
                                if (!decoded) begin status <= 8; state <= FINISH_PAYLOAD; end
                            end
                            default: begin // MERGE_IDX
                                following <= cu_end;
                                if (decoded) begin status <= 9; state <= FINISH_PAYLOAD; end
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
                    COEFF_SIGN, LEVEL_PREFIX, LEVEL_SUFFIX: begin
                        bin_count <= bin_count + 1'b1;
                        offset_v <= bypass_bit ? 9'(bypass_offset - {1'b0,range_v}) : bypass_offset[8:0];
                        case (state)
                            MPM: begin state <= bypass_bit ? MPM_HIGH : CHROMA; luma_mode <= mpm0; end
                            MPM_HIGH: begin state <= CHROMA; luma_mode <= bypass_bit ? mpm2 : 6'd1; end
                            REM_MODE_BITS: begin
                                bypass_left <= bypass_left - 1'b1;
                                remaining_mode <= {remaining_mode[3:0],bypass_bit};
                                if (bypass_left == 1) begin
                                    luma_mode <= remaining_base+6'(remaining_base>=excluded);
                                    state <= CHROMA;
                                end
                            end
                            CHROMA_MSB: begin state <= CHROMA_LSB; chroma_high<=bypass_bit; end
                            CHROMA_LSB: begin state <= CB; chroma_mode<=explicit_chroma==luma_mode ? 6'd34 : explicit_chroma; end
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
