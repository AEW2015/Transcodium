// Autonomous fixed-profile 1920x1080, qindex 60, Main 8-bit 4:2:0 encoder.
// Input is raster Y and either separate U/V planes or paired chroma groups. Each unsplit 64x64 region
// gets independent signed DC levels in all planes; the bottom row has 56/28
// valid luma/chroma rows. The first block of each inter frame uses decoded
// zero-motion LAST; remaining blocks use causal, reconstructed intra DC.
module av1_dc_gop1080_two_stream #(
    parameter bit ENABLE_BOTTOM_LUMA_AC = 0,
    parameter int INPUT_BYTES = 1,
    parameter bit FUSED_UV = 1'b0
) (
    input logic clk, rst, pixel_valid,
    input logic frame_start_valid, frame_stream,
    output logic frame_start_ready,
    input logic stream_reset_valid, stream_reset_id,
    output logic stream_reset_ready, byte_stream,
    input logic frame_publish_valid, frame_publish_ok, frame_abort,
    output logic frame_publish_ready,
    output logic pixel_ready,
    input logic [8*INPUT_BYTES*(FUSED_UV ? 2 : 1)-1:0] pixel,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, error,
    input logic [8:0] recon_sb,
    output logic [7:0] recon_y, recon_u, recon_v
);
    initial begin
        if (!(INPUT_BYTES inside {1,2,4,8,16}) || (INPUT_BYTES!=1 && ENABLE_BOTTOM_LUMA_AC) || (FUSED_UV && INPUT_BYTES!=16))
            $error("wide AV1 input supports the DC profile");
    end
    typedef enum logic [4:0] {
        INPUT_PIXELS, MODES, PREPARE, ROUND_SUM, MEAN_SELECT, DIVIDE_SEVEN, DC_DIFFERENCE,
        DC_ABSOLUTE, DC_LOOKUP, TX_SKIP, EOB, BASE, BASE_RANGE, SIGN,
        GOLOMB_PREFIX, GOLOMB_SUFFIX, NEXT_PLANE, FINISH, WAIT_TILE,
        OBU_PREFIX, OBU_SIZE, FRAME_HEADER, PAYLOAD, AC_START, AC_WAIT, AC_BASE, AC_RANGE, AC_SIGN
    } state_t;
    state_t state;
    logic [1:0] phase, plane, input_plane;
    logic [10:0] x, y;
    logic [4:0] col, row;
    logic [8:0] block_index, input_block, input_row_base;
    logic [13:0] line_sum, line_sum_v, chunk_sum_v;
    logic [19:0] sums_y [0:509], sums_u [0:509], sums_v [0:509];
    logic [7:0] decoded_y[0:509], decoded_u[0:509], decoded_v[0:509];
    logic [7:0] above_pixel[0:2][0:29], left_pixel[0:2];
    logic [7:0] last_first[0:1][0:2], pending_first[0:2];
    logic [1:0] stream_phase[0:1];
    logic frame_active, active_stream, waiting_for_publish, datapath_reset;
    logic signed [1:0] above_dc[0:2][0:29], left_dc[0:2];
    logic [7:0] top_predictor, left_predictor, last_predictor, reconstructed;
    logic signed [8:0] difference;
    logic negative_level;
    logic [7:0] abs_difference, source_mean, saved_prediction;
    logic [19:0] selected_sum, saved_sum, rounded_sum, rounding_bias;
    logic [10:0] partial_remainder, trial_divisor;
    logic [7:0] partial_quotient;
    logic partial_bit;
    logic [3:0] divide_steps;
    logic [11:0] dc_rom[0:511];
    // All possible absolute residuals for fixed qindex 60. Constant division
    // is elaboration-only. The synchronous read is shared by Y, U and V.
    initial begin
        for (int i=0; i<256; i++) begin
            dc_rom[i] = 12'((i*512+28)/57);
            dc_rom[256+i] = 12'((i*256+28)/57);
        end
    end
    assign partial_bit=partial_remainder>=trial_divisor;
    logic [11:0] magnitude, range_left, golomb;
    logic [1:0] range_groups, range_sym, base_sym;
    logic [3:0] zeros_left, golomb_bit, mode_index, mode_end;
    logic [4:0] header_index;
    logic [16:0] size_remaining;
    logic [15:0] upper, lower, split, tile_length;
    logic [3:0] symbol_index;
    logic [4:0] alphabet;
    logic token_valid, token_ready, tile_valid, tile_ready, tile_last;
    logic [7:0] tile_data;

    logic input_luma, end_chunk, end_row, end_plane, first_chunk_line;
    logic last_chunk_line;
    logic [13:0] chunk_sum;
    assign input_luma=input_plane==0;
    assign last_chunk_line=input_luma ? &y[5:0] : &y[4:0];
    assign end_chunk=input_luma ? x[5:0]==6'(64-INPUT_BYTES) : x[4:0]==5'(32-INPUT_BYTES);
    assign end_row=input_luma ? x==11'(1920-INPUT_BYTES) : x==11'(960-INPUT_BYTES);
    assign end_plane=end_row && (input_luma ? y==1079 : y==539);
    assign first_chunk_line=input_luma ? y[5:0]==0 : y[4:0]==0;
    function automatic logic [11:0] sum_sixteen(input logic [127:0] samples);
        logic [8:0] pairs [8];
        logic [9:0] quarters [4];
        logic [10:0] halves [2];
        for (int i = 0; i < 8; i++)
            pairs[i] = {1'b0,samples[16*i+:8]} + {1'b0,samples[16*i+8+:8]};
        for (int i = 0; i < 4; i++)
            quarters[i] = {1'b0,pairs[2*i]} + {1'b0,pairs[2*i+1]};
        for (int i = 0; i < 2; i++)
            halves[i] = {1'b0,quarters[2*i]} + {1'b0,quarters[2*i+1]};
        return {1'b0,halves[0]} + {1'b0,halves[1]};
    endfunction

    if (INPUT_BYTES==16) begin : sixteen_samples
        assign chunk_sum = line_sum + 14'(sum_sixteen(pixel[127:0]));
    end else if (INPUT_BYTES==8) begin : eight_samples
        wire [8:0] pair_sum [4];
        for (genvar i = 0; i < 4; i++) begin : pairs
            assign pair_sum[i] = {1'b0,pixel[i*16+:8]} + {1'b0,pixel[i*16+8+:8]};
        end
        wire [9:0] low_sum = {1'b0,pair_sum[0]} + {1'b0,pair_sum[1]};
        wire [9:0] high_sum = {1'b0,pair_sum[2]} + {1'b0,pair_sum[3]};
        wire [10:0] sample_sum = {1'b0,low_sum} + {1'b0,high_sum};
        assign chunk_sum = line_sum + 14'(sample_sum);
    end else if (INPUT_BYTES==4) begin : quad_sum
        wire [8:0] low_sum = {1'b0,pixel[7:0]} + {1'b0,pixel[15:8]};
        wire [8:0] high_sum = {1'b0,pixel[23:16]} + {1'b0,pixel[31:24]};
        wire [9:0] sample_sum = {1'b0,low_sum} + {1'b0,high_sum};
        assign chunk_sum = line_sum + 14'(sample_sum);
    end else if (INPUT_BYTES==2) begin : pair_sum
        wire [8:0] sample_sum={1'b0,pixel[15:8]}+{1'b0,pixel[7:0]};
        assign chunk_sum=line_sum+14'(sample_sum);
    end else begin : single_sum
        assign chunk_sum=line_sum+14'(pixel[7:0]);
    end

    if (FUSED_UV) begin : paired_chroma_sum
        assign chunk_sum_v = line_sum_v + 14'(sum_sixteen(pixel[255:128]));
    end else begin : separate_plane_sum
        assign chunk_sum_v = 0;
    end

    logic [8:0] sum_read_address, write_block;
    logic [19:0] sum_y_q, sum_u_q, sum_v_q, preceding_sum;
    logic [13:0] write_chunk, write_chunk_v;
    logic [19:0] preceding_sum_v;
    logic [1:0] write_plane;
    logic write_pending;

    // Each bank has one registered read address and one write port. The input
    // block address stays stable throughout a 32- or 64-sample chunk. On the
    // final sample its old sum is already available. The result is written on
    // the following clock, long before this region is visited again.
    assign sum_read_address=pixel_ready ? input_block : block_index;
    always_ff @(posedge clk) begin
        sum_y_q<=sums_y[sum_read_address];
        sum_u_q<=sums_u[sum_read_address];
        sum_v_q<=sums_v[sum_read_address];
        write_pending<=!rst && pixel_valid && pixel_ready && end_chunk;
        if(pixel_valid && pixel_ready && end_chunk) begin
            write_block<=input_block;
            write_plane<=input_plane;
            write_chunk<=chunk_sum;
            if (FUSED_UV && input_plane==1) begin
                write_chunk_v<=chunk_sum_v;
                preceding_sum_v<=first_chunk_line ? 20'd0 : sum_v_q;
            end
            preceding_sum<=first_chunk_line ? 20'd0 :
                           input_plane==0 ? sum_y_q : input_plane==1 ? sum_u_q : sum_v_q;
        end
        if(write_pending) begin
            case(write_plane)
                0:sums_y[write_block]<=preceding_sum+20'(write_chunk);
                1:begin
                    sums_u[write_block]<=preceding_sum+20'(write_chunk);
                    if (FUSED_UV) sums_v[write_block]<=preceding_sum_v+20'(write_chunk_v);
                end
                default:sums_v[write_block]<=preceding_sum+20'(write_chunk);
            endcase
        end
        if(state==DC_LOOKUP)
            magnitude<=dc_rom[{plane!=0, abs_difference}];
        if(!rst && state==NEXT_PLANE) begin
            case(plane)
                0: decoded_y[block_index]<=reconstructed;
                1: decoded_u[block_index]<=reconstructed;
                default: decoded_v[block_index]<=reconstructed;
            endcase
        end
    end
    logic ac_block, has_ac, ac_valid, ac_suffix;
    logic [2:0] ac_selection;
    logic [7:0] ac_edge, ac_query;
    assign ac_block=ENABLE_BOTTOM_LUMA_AC && row==16 && plane==0;
    assign has_ac=ac_block && ac_selection!=0;
    if(ENABLE_BOTTOM_LUMA_AC) begin : bottom_luma
        wire signed [12:0] signed_dc = negative_level ? -$signed({1'b0,magnitude}) :
                                                        $signed({1'b0,magnitude});
        av1_bottom_luma_ac ac (
            .clk,.rst,.sample_valid(pixel_ready && pixel_valid && input_plane==0 && y>=1024),
            .first_line(y==1024),.sample_x(x),.sample(pixel[7:0]),.start(state==AC_START),
            .block_col(col),.dc_level(signed_dc),.predictor(saved_prediction),
            .valid(ac_valid),.selection(ac_selection),.right_edge(ac_edge),
            .query_row(recon_sb==510),.query_pixel(ac_query)
        );
    end else begin : uniform_luma
        assign ac_valid=0;
        assign ac_selection=0;
        assign ac_edge=0;
        assign ac_query=0;
    end
    // Addresses 0..509 retain their DC-region meaning. In spatial mode,
    // address 510 streams the reconstructed bottom luma scanline on clocks.
    assign recon_y=ENABLE_BOTTOM_LUMA_AC && recon_sb==510 ? ac_query : decoded_y[recon_sb];
    assign recon_u=decoded_u[recon_sb];
    assign recon_v=decoded_v[recon_sb];

    function automatic logic [3:0] high_bit(input logic [11:0] v);
        for(int i=11;i>0;i--) if(v[i]) return 4'(i);
        return 0;
    endfunction
    function automatic logic [7:0] prefix_byte(input logic [4:0] i);
        // Temporal delimiter, then (only for a key) its sequence header.
        case(i)
            0:return 8'h12;1:return 0;2:return 8'h0a;3:return 11;
            4,5:return 0;6:return 0;7:return 8'h42;8:return 8'hab;9:return 8'hbf;
            10:return 8'hc3;11:return 8'h71;12:return 8'h6b;13:return 8'he0;14:return 8'h01;
            default:return 8'h32;
        endcase
    endfunction
    function automatic logic [7:0] frame_byte(input logic [1:0] ph,input logic [4:0] i);
        // No CDF updates, loop filters or film grain. P1/P2 read and refresh
        // slot zero, have order hints 1/2 and select a single reference.
        if(ph==0) case(i)
            0:return 8'h18;1:return 1;2:return 8'h0f;3,4:return 0;5:return 1;default:return 0;
        endcase
        else case(i)
            0:return 8'h34;1:return ph==1 ? 2 : 4;2:return 0;3:return 8'h40;
            4,5:return 0;6:return 8'h47;7:return 8'h0f;8,9:return 0;
            10:return 1;11:return 8'h10;default:return 0;
        endcase
    endfunction


    logic signed [1:0] sign_top,sign_left,sign_new;
    logic signed [2:0] sign_sum;
    logic dc_sign_zero, dc_sign_negative;
    logic [1:0] occupied_neighbors;
    always_comb begin
        selected_sum=plane==0 ? sum_y_q : plane==1 ? sum_u_q : sum_v_q;
        rounding_bias=row==16 ? (plane==0 ? 20'd1792 : 20'd448) :
                                (plane==0 ? 20'd2048 : 20'd512);
        sign_top=row==0 ? 0 : above_dc[plane][col];
        sign_left=col==0 ? 0 : left_dc[plane];
        // For equal weights the sign is the sum's sign. The bottom edge
        // uses 8*sum-left, so the left term can only change a zero sum.
        sign_sum = 3'(sign_top) + 3'(sign_left);
        sign_new=magnitude==0 ? 0 : negative_level ? -2'sd1 : 2'sd1;
    end
    assign golomb=ENABLE_BOTTOM_LUMA_AC && ac_suffix ? (ac_selection>2 ? 12'd370 : 12'd114) : magnitude-12'd14;
    assign base_sym=magnitude>=3 ? 2 : 2'(magnitude-12'd1);
    assign range_sym=range_left>=3 ? 3 : 2'(range_left);

    always_comb begin
        upper=32768;lower=0;split=0;symbol_index=0;alphabet=2;token_valid=1;
        mode_end=phase==0 ? 3 : block_index==0 ? 8 : 4;
        case(state)
            MODES:case(mode_index)
                0:begin lower=12631;alphabet=10;end // partition NONE
                1:split=1097; // skip_txfm=0
                2:if(phase==0) begin lower=17180;alphabet=13;end // key DC
                  else begin // is_inter: only first superblock uses LAST
                      if(row!=0 && col!=0) split=6230;
                      else if(row+col<=1) split=31962;
                      else split=12582;
                      symbol_index=4'(block_index==0);
                  end
                3:if(phase==0)begin lower=10137;alphabet=13;end // UV_DC
                  else if(block_index!=0)begin lower=12613;alphabet=13;end // inter frame intra DC
                  else split=15795;
                4:if(block_index!=0)begin lower=10137;alphabet=13;end else split=13121;
                5:split=7995;
                6:begin split=8733;symbol_index=1;end
                7:begin split=phase==2 ? 30593 : 31714;symbol_index=1;end
                8:split=8794;
                default:token_valid=0;
            endcase
            TX_SKIP:begin
                split=plane==0 ? 6184 : occupied_neighbors==0 ? 27185 :
                                            occupied_neighbors==1 ? 11455 : 3378;
                symbol_index=4'(magnitude==0 && !has_ac);
            end
            EOB:begin
                alphabet=11;
                if(has_ac) begin upper=32072;lower=31820;symbol_index=1;end
                else lower=plane==0 ? 32072 : 30096;
            end
            AC_BASE:begin upper=781;lower=0;symbol_index=2;alphabet=3;end
            AC_RANGE:begin upper=11277;lower=0;symbol_index=3;alphabet=4;end
            AC_SIGN:begin split=16384;symbol_index=4'(ac_selection==2 || ac_selection==4);end
            BASE:if(has_ac) begin
                alphabet=4;symbol_index=magnitude>=3 ? 3 : 4'(magnitude);
                case(symbol_index)
                    0:lower=31733;
                    1:begin upper=31733;lower=29961;end
                    2:begin upper=29961;lower=28612;end
                    default:upper=28612;
                endcase
            end else begin
                alphabet=3;symbol_index=4'(base_sym);
                case(base_sym)
                    0:lower=plane==0 ? 32290 : 11451;
                    1:begin upper=plane==0 ? 32290 : 11451;lower=plane==0 ? 30934 : 6561;end
                    default:upper=plane==0 ? 30934 : 6561;
                endcase
            end
            BASE_RANGE:begin
                alphabet=4;symbol_index=4'(range_sym);
                if(has_ac) case(range_sym)
                    0:lower=31711;
                    1:begin upper=31711;lower=30631;end
                    2:begin upper=30631;lower=29556;end
                    default:upper=29556;
                endcase
                else case(range_sym)
                    0:lower=plane==0 ? 27063 : 24490;
                    1:begin upper=plane==0 ? 27063 : 24490;lower=plane==0 ? 21838 : 19526;end
                    2:begin upper=plane==0 ? 21838 : 19526;lower=plane==0 ? 17043 : 16846;end
                    default:upper=plane==0 ? 17043 : 16846;
                endcase
            end
            SIGN:begin
                if(dc_sign_zero) split=plane==0 ? 16768 : 17536;
                else if(dc_sign_negative) split=plane==0 ? 19712 : 19840;
                else split=plane==0 ? 13952 : 15488;
                symbol_index=4'(negative_level);
            end
            GOLOMB_PREFIX,GOLOMB_SUFFIX:begin
                split=16384;symbol_index=4'(state==GOLOMB_SUFFIX && golomb[golomb_bit]);
            end
            FINISH:;
            default:token_valid=0;
        endcase
        if(split!=0) begin upper=symbol_index==0 ? 16'd32768 : split;lower=symbol_index==0 ? split : 0;end
    end
    av1_tile_range_writer #(.CAPACITY(32768)) writer (
        .clk,.rst(datapath_reset),.in_valid(token_valid),.in_ready(token_ready),.finish(state==FINISH),
        .icdf_before(upper),.icdf_after(lower),.symbol_index,.alphabet_size(alphabet),
        .out_valid(tile_valid),.out_ready(tile_ready),.out_byte(tile_data),.out_last(tile_last),
        .tile_length,.error
    );
    assign datapath_reset=rst || (frame_abort && frame_active);
    assign pixel_ready=!datapath_reset && frame_active && !waiting_for_publish && state==INPUT_PIXELS;
    assign frame_publish_ready=!datapath_reset && frame_active && waiting_for_publish;
    assign frame_start_ready=!rst && !frame_active && state==INPUT_PIXELS &&
                             !(stream_reset_valid && stream_reset_id==frame_stream);
    assign stream_reset_ready=!rst && (!frame_active || stream_reset_id!=active_stream);
    assign byte_stream=active_stream;

    always_ff @(posedge clk) begin
        if(rst) begin
            frame_active<=0;
            waiting_for_publish<=0;
            active_stream<=0;
            phase<=0;
            stream_phase[0]<=0;
            stream_phase[1]<=0;
        end else begin
            if(stream_reset_valid && stream_reset_ready) stream_phase[stream_reset_id]<=0;
            if(frame_start_valid && frame_start_ready) begin
                frame_active<=1;
                active_stream<=frame_stream;
                phase<=stream_phase[frame_stream];
            end
            if(state==NEXT_PLANE && block_index==0) pending_first[plane]<=reconstructed;
            if(byte_valid && byte_ready && byte_last) waiting_for_publish<=1;
            if(frame_publish_valid && frame_publish_ready) begin
                frame_active<=0;
                waiting_for_publish<=0;
                if(frame_publish_ok) begin
                    stream_phase[active_stream]<=phase==2 ? 0 : phase+1'b1;
                    for(int p=0;p<3;p++) last_first[active_stream][p]<=pending_first[p];
                end
            end
            if(frame_abort && frame_active) begin
                frame_active<=0;
                waiting_for_publish<=0;
            end
        end
    end
    assign tile_ready=state==PAYLOAD && byte_ready;
    always_comb begin
        byte_valid=1;byte_last=0;byte_data=0;
        case(state)
            OBU_PREFIX:byte_data=phase!=0 && header_index==2 ? 8'h32 : prefix_byte(header_index);
            OBU_SIZE:byte_data={size_remaining>=128,size_remaining[6:0]};
            FRAME_HEADER:byte_data=frame_byte(phase,header_index);
            PAYLOAD:begin byte_valid=tile_valid;byte_data=tile_data;byte_last=tile_last;end
            default:byte_valid=0;
        endcase
    end

    always_ff @(posedge clk) begin
        if(datapath_reset) begin
            state<=INPUT_PIXELS;plane<=0;input_plane<=0;x<=0;y<=0;
            row<=0;col<=0;block_index<=0;line_sum<=0;mode_index<=0;header_index<=0;
            line_sum_v<=0;
            input_block<=0;input_row_base<=0;reconstructed<=128;range_left<=0;range_groups<=0;
            ac_suffix<=0;zeros_left<=0;golomb_bit<=0;size_remaining<=0;
            // Neighbors are read only when a preceding block has written them.
            // A key predicts its first block from 128 independently of LAST.
        end else case(state)
            INPUT_PIXELS:if(pixel_valid && pixel_ready) begin
                line_sum<=end_chunk ? 0 : chunk_sum;
                if(FUSED_UV && input_plane==1) line_sum_v<=end_chunk ? 0 : chunk_sum_v;
                if(end_plane) begin
                    input_block<=0;
                    input_row_base<=0;
                end else if(end_row && last_chunk_line) begin
                    input_row_base<=input_row_base+9'd30;
                    input_block<=input_row_base+9'd30;
                end else if(end_row) input_block<=input_row_base;
                else if(end_chunk) input_block<=input_block+1'b1;
                if(end_row) begin x<=0;y<=end_plane ? 0 : y+1'b1;end else x<=x+11'(INPUT_BYTES);
                if(end_plane) begin
                    if(input_plane==(FUSED_UV ? 1 : 2)) begin
                        input_plane<=0;plane<=0;row<=0;col<=0;block_index<=0;mode_index<=0;state<=MODES;
                    end else input_plane<=input_plane+1'b1;
                end
            end
            MODES:if(token_ready) begin
                if(mode_index==mode_end)state<=PREPARE;else mode_index<=mode_index+1'b1;
            end
            PREPARE:begin
                saved_sum<=selected_sum;
                top_predictor<=above_pixel[plane][col];
                left_predictor<=left_pixel[plane];
                last_predictor<=last_first[active_stream][plane];
                // TX_SKIP and SIGN use this same neighborhood until NEXT_PLANE.
                occupied_neighbors <= 2'(sign_top != 0) + 2'(sign_left != 0);
                dc_sign_zero <= sign_sum == 0 && (row != 16 || sign_left == 0);
                dc_sign_negative <= sign_sum[2] || (row == 16 && sign_sum == 0 && sign_left == 2'sd1);
                state<=ROUND_SUM;
            end
            ROUND_SUM: begin
                rounded_sum<=saved_sum+rounding_bias;
                if(block_index==0) saved_prediction<=phase==0 ? 8'd128 : last_predictor;
                else if(col==0) saved_prediction<=top_predictor;
                else if(row==0) saved_prediction<=left_predictor;
                else saved_prediction<=8'((9'(top_predictor)+9'(left_predictor)+9'd1)>>1);
                state<=MEAN_SELECT;
            end
            MEAN_SELECT: if(row==16) begin
                // 3584 = 512*7 for luma and 896 = 128*7 for chroma.
                partial_remainder<=plane==0 ? rounded_sum[19:9] : rounded_sum[17:7];
                trial_divisor<=11'd896;
                partial_quotient<=0;
                divide_steps<=8;
                state<=DIVIDE_SEVEN;
            end else begin
                source_mean<=plane==0 ? rounded_sum[19:12] : rounded_sum[17:10];
                state<=DC_DIFFERENCE;
            end
            DIVIDE_SEVEN:begin
                if(partial_bit) partial_remainder<=partial_remainder-trial_divisor;
                trial_divisor<=trial_divisor>>1;
                partial_quotient<={partial_quotient[6:0],partial_bit};
                divide_steps<=divide_steps-1'b1;
                if(divide_steps==1)begin
                    source_mean<={partial_quotient[6:0],partial_bit};
                    state<=DC_DIFFERENCE;
                end
            end
            DC_DIFFERENCE:begin
                difference<=$signed({1'b0,source_mean})-$signed({1'b0,saved_prediction});
                // For this DC quantizer, the AV1 integer inverse on every
                // signed 8-bit residual reconstructs its source mean exactly.
                // The independent test exhausts both planes and all 511 deltas.
                reconstructed<=source_mean;
                state<=DC_ABSOLUTE;
            end
            DC_ABSOLUTE:begin
                negative_level<=difference[8];
                abs_difference<=8'(difference[8] ? -difference : difference);
                state<=DC_LOOKUP;
            end
            DC_LOOKUP:state<=ac_block ? AC_START : TX_SKIP;
            AC_START:state<=AC_WAIT;
            AC_WAIT:if(ac_valid)state<=TX_SKIP;
            TX_SKIP:if(token_ready)begin ac_suffix<=0;state<=magnitude==0 && !has_ac ? NEXT_PLANE : EOB;end
            EOB:if(token_ready)state<=has_ac ? AC_BASE : BASE;
            AC_BASE:if(token_ready)begin range_groups<=0;state<=AC_RANGE;end
            AC_RANGE:if(token_ready)begin
                if(range_groups==3)state<=BASE;else range_groups<=range_groups+1'b1;
            end
            BASE:if(token_ready)begin
                range_groups<=0;range_left<=magnitude-3;state<=magnitude>=3 ? BASE_RANGE : has_ac && magnitude==0 ? AC_SIGN : SIGN;
            end
            BASE_RANGE:if(token_ready)begin
                if(range_left<3 || range_groups==3)state<=SIGN;
                else begin range_groups<=range_groups+1'b1;range_left<=range_left-3;end
            end
            SIGN:if(token_ready)begin
                zeros_left<=high_bit(golomb);golomb_bit<=high_bit(golomb);
                if(magnitude<15)state<=has_ac ? AC_SIGN : NEXT_PLANE;else state<=golomb==1 ? GOLOMB_SUFFIX : GOLOMB_PREFIX;
            end
            AC_SIGN:if(token_ready)begin
                ac_suffix<=1;
                zeros_left<=ac_selection>2 ? 8 : 6;
                golomb_bit<=ac_selection>2 ? 8 : 6;
                state<=GOLOMB_PREFIX;
            end
            GOLOMB_PREFIX:if(token_ready)begin
                if(zeros_left==1)state<=GOLOMB_SUFFIX;else zeros_left<=zeros_left-1'b1;
            end
            GOLOMB_SUFFIX:if(token_ready)begin
                if(golomb_bit==0)state<=has_ac && !ac_suffix ? AC_SIGN : NEXT_PLANE;else golomb_bit<=golomb_bit-1'b1;
            end
            NEXT_PLANE:begin
                above_dc[plane][col]<=sign_new;left_dc[plane]<=sign_new;
                above_pixel[plane][col]<=reconstructed;left_pixel[plane]<=ac_block ? ac_edge : reconstructed;
                if(plane<2)begin plane<=plane+1'b1;state<=PREPARE;end
                else if(block_index==509)state<=FINISH;
                else begin
                    block_index<=block_index+1'b1;
                    if(col==29)begin col<=0;row<=row+1'b1;end else col<=col+1'b1;
                    plane<=0;mode_index<=0;state<=MODES;
                end
            end
            FINISH:if(token_ready)state<=WAIT_TILE;
            WAIT_TILE:if(tile_valid)begin
                size_remaining<=17'(tile_length)+(phase==0 ? 7 : 13);header_index<=0;state<=OBU_PREFIX;
            end
            OBU_PREFIX:if(byte_ready)begin
                if(header_index==(phase==0 ? 15 : 2))state<=OBU_SIZE;
                else header_index<=header_index+1'b1;
            end
            OBU_SIZE:if(byte_ready)begin
                if(size_remaining<128)begin header_index<=0;state<=FRAME_HEADER;end
                else size_remaining<=size_remaining>>7;
            end
            FRAME_HEADER:if(byte_ready)begin
                if(header_index==(phase==0 ? 6 : 12))state<=PAYLOAD;
                else header_index<=header_index+1'b1;
            end
            PAYLOAD:if(tile_ready && tile_valid && tile_last)begin
                state<=INPUT_PIXELS;
            end
            default:state<=INPUT_PIXELS;
        endcase
    end
endmodule
