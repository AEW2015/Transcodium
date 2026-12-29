`timescale 1ns/1ps
// Banked 16x16 inverse transform. Each column pair reuses ten lanes
// for the horizontal pass then the upper and lower mirrored samples.
module av2_ac_inverse #(
    parameter int N = 55  // complete diagonals through u+v=9
) (
    input logic [11:0] quant_step,
    input logic clk, reset, start,
    output logic [3:0] col,
    output logic [2:0] row,
    output logic signed [12:0] delta, reflected,
    output logic valid,
    input logic [10:0] dc,
    input logic [(N-1)*8-1:0] ac,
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
            8: kernel = 64'h40c0c04040c0c040;
            9: kernel = 64'h462ba9f75ae6b039;
            default: kernel = '0;
        endcase
    endfunction

    localparam logic [1:0] IDLE=0, ROW=1, VERTICAL=2;
    logic running;
`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!reset && start) assert(quant_step<=1120);
`endif
    logic [2:0] pair_id;
    logic [5:0] slot;
    logic [10:0] dc_q;
    logic [(N-1)*8-1:0] ac_q;
    wire last = &pair_id && slot == 32;
    wire [1:0] op = !running ? IDLE : slot < 10 ? ROW : slot >= 17 ? VERTICAL : IDLE;
    wire [4:0] vi = slot[4:0] - 5'd17;
    wire [3:0] column = vi[3] ? {1'b1,~pair_id} : {1'b0,pair_id};
    logic [1:0] phase [0:5];
    logic [6:0] tag [0:5];
    always_ff @(posedge clk) begin
        if (reset) running <= 0;
        else if (start) begin
            running <= 1;
            pair_id <= 0;
            slot <= 0;
            dc_q <= dc;
            ac_q <= ac;
        end else if (running) begin
            slot <= slot == 32 ? 0 : slot + 1'b1;
            if (slot == 32) pair_id <= pair_id + 1'b1;
            if (last) running <= 0;
        end
        phase[0] <= op;
        tag[0] <= {column,vi[2:0]};
        for (int i=1; i<6; i++) begin
            phase[i] <= phase[i-1];
            tag[i] <= tag[i-1];
        end
        if (reset) for (int i=0; i<6; i++) phase[i] <= IDLE;
    end
    assign valid = phase[5] == VERTICAL;
    assign {col,row} = tag[5];
    assign done = valid && col == 8 && row == 7;
    logic signed [15:0] lo [0:9], hi [0:9];
    logic signed [25:0] product [0:9];
    for (genvar u=0; u<10; u++) begin : lane
        localparam logic [63:0] K = kernel(u);
        wire signed [15:0] frequency_row [0:9];
        wire signed [17:0] dequant [0:7];
        wire signed [17:0] vertical [0:7];
        for (genvar v=0; v<10; v++) begin : pos
            // §5.20.7.30 scan index for vertical v and horizontal u.
            localparam int IDX = (v+u)*(v+u+1)/2+u;
            if (IDX==0) begin : dc_lane
                assign frequency_row[v] = 16'($signed(dc_q));
            end else if (IDX<N) begin : ac_lane
                assign frequency_row[v] = 16'($signed(ac_q[(IDX-1)*8+:8]));
            end else begin : unused_lane
                assign frequency_row[v] = 0;
            end
            if (v<8) begin: tap_pair
            localparam logic signed [7:0] TAP = K[8*v+:8];
            assign dequant[v] = 18'(TAP * $signed({1'b0,quant_step}));
            assign vertical[v] = 18'(TAP);
            end
        end

        logic signed [15:0] sample;
        logic signed [17:0] factor;
        always_ff @(posedge clk) begin
            case (op)
                ROW: begin
                    sample <= frequency_row[slot[3:0]];
                    factor <= dequant[pair_id[2:0]];
                end
                default: begin
                    sample <= vi[3] ? hi[u] : lo[u];
                    factor <= vertical[vi[2:0]];
                end
            endcase
            product[u] <= sample * factor;
        end
    end

    // 10 * 90 * 32768 < 2^25. No truncation of valid intermediate sums.
    logic signed [25:0] pair_sum [0:3];
    logic signed [25:0] even, odd, plus, minus, rounded, mirrored;
    wire signed [25:0] bias = phase[4] == ROW ? 26'sd32 : 26'sd4096;
    always_ff @(posedge clk) begin
        pair_sum[0] <= product[0]+product[2];
        pair_sum[1] <= product[4]+product[6]+product[8];
        pair_sum[2] <= product[1]+product[3];
        pair_sum[3] <= product[5]+product[7]+product[9];
        even <= pair_sum[0]+pair_sum[1];
        odd <= pair_sum[2]+pair_sum[3];
        plus <= even + odd;
        minus <= even - odd;
        rounded <= plus + bias;
        mirrored <= minus + bias;
    end

    // Signed saturation after the first pass. Keep the full signed
    // second pass until the caller adds the predictor and clips to 8 bits.
    function automatic logic [15:0] horizontal(input logic signed [25:0] s);
        if (s > 26'sd2097151) return 16'h7fff;
        if (s < -26'sd2097152) return 16'h8000;
        return s[21:6];
    endfunction

    assign delta = rounded[25:13];
    assign reflected = mirrored[25:13];
    always_ff @(posedge clk) if (phase[5] == ROW) begin
        for (int i=0; i<9; i++) begin
            lo[i] <= lo[i+1];
            hi[i] <= hi[i+1];
        end
        lo[9] <= horizontal(rounded);
        hi[9] <= horizontal(mirrored);
    end
endmodule
