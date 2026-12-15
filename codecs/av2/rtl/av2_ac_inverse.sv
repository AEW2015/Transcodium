`timescale 1ns/1ps
// AV2 8-bit Q80, intra DC prediction, 16x16 DCT_DCT. Capture all inputs
// at start. Do not start another block before the single-cycle done pulse.
// Horizontal dot products give mirrored x and 15-x by even +/- odd lanes.
// Two such edge columns feed 2 bottom samples per pair. The first mirror
// column also supplies both right-edge samples of every vertical pair.
module av2_ac_inverse #(
    parameter int N = 36  // retained scan positions including DC, 2..36
) (
    input logic clk, reset, start,
    input logic [7:0] pred,
    input logic [10:0] dc,
    input logic [(N-1)*8-1:0] ac,
    output logic [11:0] bottom_sum, right_sum,
    output logic done
);
    // §7.15.2.1 Dct_Kernel16[f][0..7], low byte x=0.
    function automatic logic [63:0] kernel(input int f);
        case (f)
            0: kernel = 64'h40_40_40_40_40_40_40_40;
            1: kernel = 64'h09_1a_2b_39_46_50_57_5a;
            2: kernel = 64'ha7_b5_ce_ee_12_32_4b_59;
            3: kernel = 64'he6_ba_a6_b0_d5_09_39_57;
            4: kernel = 64'h53_23_dd_ad_ad_dd_23_53;
            5: kernel = 64'h2b_5a_39_e6_a9_ba_09_50;
            6: kernel = 64'hb5_12_59_32_ce_a7_ee_4b;
            7: kernel = 64'hc7_b0_1a_5a_09_a9_d5_46;
            default: kernel = '0;
        endcase
    endfunction

    localparam logic [1:0] IDLE=0, ROW=1, BOTTOM=2, RIGHT=3;
    logic running;
    logic [3:0] pair_id, slot;
    logic [7:0] prediction;
    logic [10:0] dc_q;
    logic [(N-1)*8-1:0] ac_q;
    wire last = pair_id == 8 && slot == 7;
    wire [1:0] op = !running ? IDLE : pair_id == 8 ? RIGHT :
                    slot < 8 ? ROW : slot >= 14 ? BOTTOM : IDLE;

    // Slots 0..7 launch the horizontal transforms of frequency rows 0..7.
    // At slot 14 the final row is available, including rounding and clip.
    always_ff @(posedge clk) begin
        if (reset) running <= 0;
        else if (start) begin
            running <= 1;
            pair_id <= 0;
            slot <= 0;
            prediction <= pred;
            dc_q <= dc;
            ac_q <= ac;
        end else if (running) begin
            slot <= slot + 1'b1;
            if (&slot) pair_id <= pair_id + 1'b1;
            if (last) running <= 0;
        end
    end

    logic [1:0] phase [0:6];
    logic [5:0] first_pair;
    logic [6:0] final_pair;
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int i=0; i<7; i++) phase[i] <= IDLE;
            final_pair <= 0;
            first_pair <= 0;
        end else begin
            phase[0] <= op;
            for (int i=1; i<7; i++) phase[i] <= phase[i-1];
            first_pair <= {first_pair[4:0], pair_id == 0};
            final_pair <= {final_pair[5:0], running && last};
        end
    end

    logic signed [15:0] lo [0:7], hi [0:7], edge_col [0:7];
    logic signed [25:0] product [0:7];
    for (genvar u=0; u<8; u++) begin : lane
        localparam logic [63:0] K = kernel(u);
        localparam logic signed [7:0] B = (u%2 == 0) ? $signed(K[7:0]) : -$signed(K[7:0]);
        wire signed [15:0] row [0:7];
        wire signed [13:0] dequant [0:7];
        wire signed [13:0] vertical [0:7];
        for (genvar v=0; v<8; v++) begin : pos
            // §5.20.7.30 scan index for vertical v and horizontal u.
            localparam int IDX = (v+u)*(v+u+1)/2+u;
            if (IDX==0) begin : dc_lane
                assign row[v] = 16'($signed(dc_q));
            end else if (IDX<N) begin : ac_lane
                assign row[v] = 16'($signed(ac_q[(IDX-1)*8+:8]));
            end else begin : unused_lane
                assign row[v] = 0;
            end
            localparam logic signed [7:0] TAP = K[8*v+:8];
            assign dequant[v] = 14'(TAP * 49);
            assign vertical[v] = 14'(TAP);
        end

        logic signed [15:0] sample;
        logic signed [13:0] factor;
        always_ff @(posedge clk) begin
            case (op)
                ROW: begin
                    sample <= row[slot[2:0]];
                    factor <= dequant[pair_id[2:0]];
                end
                BOTTOM: begin
                    sample <= slot[0] ? hi[u] : lo[u];
                    factor <= 14'(B);
                end
                default: begin
                    sample <= edge_col[u];
                    factor <= vertical[slot[2:0]];
                end
            endcase
            product[u] <= sample * factor;
        end
    end

    // 8 * 90 * 32768 < 2^25. No truncation of valid intermediate sums.
    logic signed [25:0] pair_sum [0:3];
    logic signed [25:0] even, odd, plus, minus, rounded, mirrored;
    wire signed [25:0] bias = phase[4] == ROW ? 26'sd32 : {5'd0,prediction,1'b1,12'd0};
    always_ff @(posedge clk) begin
        pair_sum[0] <= product[0]+product[2];
        pair_sum[1] <= product[4]+product[6];
        pair_sum[2] <= product[1]+product[3];
        pair_sum[3] <= product[5]+product[7];
        even <= pair_sum[0]+pair_sum[1];
        odd <= pair_sum[2]+pair_sum[3];
        plus <= even + odd;
        minus <= even - odd;
        rounded <= plus + bias;
        mirrored <= minus + bias;
    end

    // Positive half-up rounding applies to both signs. The first pass
    // clips after >>6. The second pass folds an 8-bit prediction into
    // the >>13 bias. Clipping the sum to [0,255] absorbs the intermediate
    // residual clip to [-256,255] for any 8-bit prediction.
    function automatic logic [15:0] horizontal(input logic signed [25:0] s);
        if (s > 26'sd2097151) return 16'h7fff;
        if (s < -26'sd2097152) return 16'h8000;
        return s[21:6];
    endfunction

    function automatic logic [7:0] pixel(input logic signed [25:13] s);
        if (s[25]) return 0;
        if (|s[24:21]) return 255;
        return s[20:13];
    endfunction

    logic [7:0] px, reflected;
    always_ff @(posedge clk) begin
        if (phase[5] == ROW) begin
            for (int i=0; i<7; i++) begin
                lo[i] <= lo[i+1];
                hi[i] <= hi[i+1];
                if (first_pair[5]) edge_col[i] <= edge_col[i+1];
            end
            lo[7] <= horizontal(rounded);
            hi[7] <= horizontal(mirrored);
            if (first_pair[5]) edge_col[7] <= horizontal(mirrored);
        end
        px <= pixel(rounded[25:13]);
        reflected <= pixel(mirrored[25:13]);
        if (reset || start) begin
            bottom_sum <= 0;
            right_sum <= 0;
            done <= 0;
        end else begin
            if (phase[6] == BOTTOM) bottom_sum <= bottom_sum + 12'(px);
            if (phase[6] == RIGHT) right_sum <= right_sum + 12'(px) + 12'(reflected);
            done <= final_pair[6];
        end
    end
endmodule
