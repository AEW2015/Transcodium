`timescale 1ns/1ps
// Pinned generated 16-point forward butterfly with per-vector precision.
module su65_shared_fdct(
    input logic clk, reset, in_valid,
    input logic cos12,
    input logic signed [17:0] samples [0:15],
    output logic out_valid,
    output logic signed [17:0] result [0:15]
);
    function automatic logic signed [17:0] clamp16(input logic signed [18:0] x);
        logic overflow;
        overflow = x[18:15] != {4{x[18]}};
        return {{3{x[18]}}, overflow ? {15{~x[18]}} : x[14:0]};
    endfunction
    // Stage 1 captures the vector. Stages 2 through 6 each take
    // two cycles, with independent precision for multiply and rounding.
    logic [9:0] phase;
    always_ff @(posedge clk) phase <= {phase[8:0], cos12};
    logic signed [17:0] s1 [0:15];
    always_ff @(posedge clk) s1[0] <= samples[0] + samples[15];
    always_ff @(posedge clk) s1[1] <= samples[1] + samples[14];
    always_ff @(posedge clk) s1[2] <= samples[2] + samples[13];
    always_ff @(posedge clk) s1[3] <= samples[3] + samples[12];
    always_ff @(posedge clk) s1[4] <= samples[4] + samples[11];
    always_ff @(posedge clk) s1[5] <= samples[5] + samples[10];
    always_ff @(posedge clk) s1[6] <= samples[6] + samples[9];
    always_ff @(posedge clk) s1[7] <= samples[7] + samples[8];
    always_ff @(posedge clk) s1[8] <= samples[7] - samples[8];
    always_ff @(posedge clk) s1[9] <= samples[6] - samples[9];
    always_ff @(posedge clk) s1[10] <= samples[5] - samples[10];
    always_ff @(posedge clk) s1[11] <= samples[4] - samples[11];
    always_ff @(posedge clk) s1[12] <= samples[3] - samples[12];
    always_ff @(posedge clk) s1[13] <= samples[2] - samples[13];
    always_ff @(posedge clk) s1[14] <= samples[1] - samples[14];
    always_ff @(posedge clk) s1[15] <= samples[0] - samples[15];
    logic signed [17:0] s2 [0:15];
    logic signed [17:0] hold2_0;
    always_ff @(posedge clk) begin hold2_0 <= s1[0] + s1[7]; s2[0] <= hold2_0; end
    logic signed [17:0] hold2_1;
    always_ff @(posedge clk) begin hold2_1 <= s1[1] + s1[6]; s2[1] <= hold2_1; end
    logic signed [17:0] hold2_2;
    always_ff @(posedge clk) begin hold2_2 <= s1[2] + s1[5]; s2[2] <= hold2_2; end
    logic signed [17:0] hold2_3;
    always_ff @(posedge clk) begin hold2_3 <= s1[3] + s1[4]; s2[3] <= hold2_3; end
    logic signed [17:0] hold2_4;
    always_ff @(posedge clk) begin hold2_4 <= s1[3] - s1[4]; s2[4] <= hold2_4; end
    logic signed [17:0] hold2_5;
    always_ff @(posedge clk) begin hold2_5 <= s1[2] - s1[5]; s2[5] <= hold2_5; end
    logic signed [17:0] hold2_6;
    always_ff @(posedge clk) begin hold2_6 <= s1[1] - s1[6]; s2[6] <= hold2_6; end
    logic signed [17:0] hold2_7;
    always_ff @(posedge clk) begin hold2_7 <= s1[0] - s1[7]; s2[7] <= hold2_7; end
    logic signed [17:0] hold2_8;
    always_ff @(posedge clk) begin hold2_8 <= s1[8]; s2[8] <= hold2_8; end
    logic signed [17:0] hold2_9;
    always_ff @(posedge clk) begin hold2_9 <= s1[9]; s2[9] <= hold2_9; end
    (* use_dsp = "yes" *) logic signed [31:0] m2_10b;
    always_ff @(posedge clk) m2_10b <= s1[13] * (phase[0] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m2_10_sum;
    assign m2_10_sum = m2_10b - m2_13b;
    always_ff @(posedge clk) s2[10] <= (phase[1] ? m2_10_sum[29:12] : m2_10_sum[30:13]) + 18'((phase[1] ? m2_10_sum[11] : m2_10_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m2_11b;
    always_ff @(posedge clk) m2_11b <= s1[12] * (phase[0] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m2_11_sum;
    assign m2_11_sum = m2_11b - m2_12b;
    always_ff @(posedge clk) s2[11] <= (phase[1] ? m2_11_sum[29:12] : m2_11_sum[30:13]) + 18'((phase[1] ? m2_11_sum[11] : m2_11_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m2_12b;
    always_ff @(posedge clk) m2_12b <= s1[11] * (phase[0] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m2_12_sum;
    assign m2_12_sum = m2_11b + m2_12b;
    always_ff @(posedge clk) s2[12] <= (phase[1] ? m2_12_sum[29:12] : m2_12_sum[30:13]) + 18'((phase[1] ? m2_12_sum[11] : m2_12_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m2_13b;
    always_ff @(posedge clk) m2_13b <= s1[10] * (phase[0] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m2_13_sum;
    assign m2_13_sum = m2_10b + m2_13b;
    always_ff @(posedge clk) s2[13] <= (phase[1] ? m2_13_sum[29:12] : m2_13_sum[30:13]) + 18'((phase[1] ? m2_13_sum[11] : m2_13_sum[12]));
    logic signed [17:0] hold2_14;
    always_ff @(posedge clk) begin hold2_14 <= s1[14]; s2[14] <= hold2_14; end
    logic signed [17:0] hold2_15;
    always_ff @(posedge clk) begin hold2_15 <= s1[15]; s2[15] <= hold2_15; end
    logic signed [17:0] s3 [0:15];
    logic signed [17:0] hold3_0;
    always_ff @(posedge clk) begin hold3_0 <= s2[0] + s2[3]; s3[0] <= hold3_0; end
    logic signed [17:0] hold3_1;
    always_ff @(posedge clk) begin hold3_1 <= s2[1] + s2[2]; s3[1] <= hold3_1; end
    logic signed [17:0] hold3_2;
    always_ff @(posedge clk) begin hold3_2 <= s2[1] - s2[2]; s3[2] <= hold3_2; end
    logic signed [17:0] hold3_3;
    always_ff @(posedge clk) begin hold3_3 <= s2[0] - s2[3]; s3[3] <= hold3_3; end
    logic signed [17:0] hold3_4;
    always_ff @(posedge clk) begin hold3_4 <= s2[4]; s3[4] <= hold3_4; end
    (* use_dsp = "yes" *) logic signed [31:0] m3_5b;
    always_ff @(posedge clk) m3_5b <= s2[6] * (phase[2] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m3_5_sum;
    assign m3_5_sum = m3_5b - m3_6b;
    always_ff @(posedge clk) s3[5] <= (phase[3] ? m3_5_sum[29:12] : m3_5_sum[30:13]) + 18'((phase[3] ? m3_5_sum[11] : m3_5_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m3_6b;
    always_ff @(posedge clk) m3_6b <= s2[5] * (phase[2] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m3_6_sum;
    assign m3_6_sum = m3_5b + m3_6b;
    always_ff @(posedge clk) s3[6] <= (phase[3] ? m3_6_sum[29:12] : m3_6_sum[30:13]) + 18'((phase[3] ? m3_6_sum[11] : m3_6_sum[12]));
    logic signed [17:0] hold3_7;
    always_ff @(posedge clk) begin hold3_7 <= s2[7]; s3[7] <= hold3_7; end
    logic signed [17:0] hold3_8;
    always_ff @(posedge clk) begin hold3_8 <= s2[8] + s2[11]; s3[8] <= hold3_8; end
    logic signed [17:0] hold3_9;
    always_ff @(posedge clk) begin hold3_9 <= s2[9] + s2[10]; s3[9] <= hold3_9; end
    logic signed [17:0] hold3_10;
    always_ff @(posedge clk) begin hold3_10 <= s2[9] - s2[10]; s3[10] <= hold3_10; end
    logic signed [17:0] hold3_11;
    always_ff @(posedge clk) begin hold3_11 <= s2[8] - s2[11]; s3[11] <= hold3_11; end
    logic signed [17:0] hold3_12;
    always_ff @(posedge clk) begin hold3_12 <= s2[15] - s2[12]; s3[12] <= hold3_12; end
    logic signed [17:0] hold3_13;
    always_ff @(posedge clk) begin hold3_13 <= s2[14] - s2[13]; s3[13] <= hold3_13; end
    logic signed [17:0] hold3_14;
    always_ff @(posedge clk) begin hold3_14 <= s2[14] + s2[13]; s3[14] <= hold3_14; end
    logic signed [17:0] hold3_15;
    always_ff @(posedge clk) begin hold3_15 <= s2[15] + s2[12]; s3[15] <= hold3_15; end
    logic signed [17:0] s4 [0:15];
    (* use_dsp = "yes" *) logic signed [31:0] m4_0a;
    always_ff @(posedge clk) m4_0a <= s3[0] * (phase[4] ? 14'sd2896 : 14'sd5793);
    (* use_dsp = "yes" *) logic signed [31:0] m4_0b;
    always_ff @(posedge clk) m4_0b <= s3[1] * (phase[4] ? 14'sd2896 : 14'sd5793);
    logic signed [30:0] m4_0_sum;
    assign m4_0_sum = m4_0a + m4_0b;
    always_ff @(posedge clk) s4[0] <= (phase[5] ? m4_0_sum[29:12] : m4_0_sum[30:13]) + 18'((phase[5] ? m4_0_sum[11] : m4_0_sum[12]));
    logic signed [30:0] m4_1_sum;
    assign m4_1_sum = m4_0a - m4_0b;
    always_ff @(posedge clk) s4[1] <= (phase[5] ? m4_1_sum[29:12] : m4_1_sum[30:13]) + 18'((phase[5] ? m4_1_sum[11] : m4_1_sum[12]));
    (* use_dsp = "yes" *) logic signed [30:0] m4_2a;
    always_ff @(posedge clk) m4_2a <= s3[2] * (phase[4] ? 13'sd1567 : 13'sd3135);
    (* use_dsp = "yes" *) logic signed [31:0] m4_2b;
    always_ff @(posedge clk) m4_2b <= s3[3] * (phase[4] ? 14'sd3784 : 14'sd7568);
    logic signed [30:0] m4_2_sum;
    assign m4_2_sum = m4_2a + m4_2b;
    always_ff @(posedge clk) s4[2] <= (phase[5] ? m4_2_sum[29:12] : m4_2_sum[30:13]) + 18'((phase[5] ? m4_2_sum[11] : m4_2_sum[12]));
    (* use_dsp = "yes" *) logic signed [30:0] m4_3a;
    always_ff @(posedge clk) m4_3a <= s3[3] * (phase[4] ? 13'sd1567 : 13'sd3135);
    (* use_dsp = "yes" *) logic signed [31:0] m4_3b;
    always_ff @(posedge clk) m4_3b <= s3[2] * (phase[4] ? -14'sd3784 : -14'sd7568);
    logic signed [30:0] m4_3_sum;
    assign m4_3_sum = m4_3a + m4_3b;
    always_ff @(posedge clk) s4[3] <= (phase[5] ? m4_3_sum[29:12] : m4_3_sum[30:13]) + 18'((phase[5] ? m4_3_sum[11] : m4_3_sum[12]));
    logic signed [17:0] hold4_4;
    always_ff @(posedge clk) begin hold4_4 <= s3[4] + s3[5]; s4[4] <= hold4_4; end
    logic signed [17:0] hold4_5;
    always_ff @(posedge clk) begin hold4_5 <= s3[4] - s3[5]; s4[5] <= hold4_5; end
    logic signed [17:0] hold4_6;
    always_ff @(posedge clk) begin hold4_6 <= s3[7] - s3[6]; s4[6] <= hold4_6; end
    logic signed [17:0] hold4_7;
    always_ff @(posedge clk) begin hold4_7 <= s3[7] + s3[6]; s4[7] <= hold4_7; end
    logic signed [17:0] hold4_8;
    always_ff @(posedge clk) begin hold4_8 <= s3[8]; s4[8] <= hold4_8; end
    (* use_dsp = "yes" *) logic signed [31:0] m4_9a;
    always_ff @(posedge clk) m4_9a <= s3[9] * (phase[4] ? -14'sd3784 : -14'sd7568);
    (* use_dsp = "yes" *) logic signed [30:0] m4_9b;
    always_ff @(posedge clk) m4_9b <= s3[14] * (phase[4] ? 13'sd1567 : 13'sd3135);
    logic signed [30:0] m4_9_sum;
    assign m4_9_sum = m4_9a + m4_9b;
    always_ff @(posedge clk) s4[9] <= (phase[5] ? m4_9_sum[29:12] : m4_9_sum[30:13]) + 18'((phase[5] ? m4_9_sum[11] : m4_9_sum[12]));
    (* use_dsp = "yes" *) logic signed [30:0] m4_10a;
    always_ff @(posedge clk) m4_10a <= s3[10] * (phase[4] ? -13'sd1567 : -13'sd3135);
    (* use_dsp = "yes" *) logic signed [31:0] m4_10b;
    always_ff @(posedge clk) m4_10b <= s3[13] * (phase[4] ? -14'sd3784 : -14'sd7568);
    logic signed [30:0] m4_10_sum;
    assign m4_10_sum = m4_10a + m4_10b;
    always_ff @(posedge clk) s4[10] <= (phase[5] ? m4_10_sum[29:12] : m4_10_sum[30:13]) + 18'((phase[5] ? m4_10_sum[11] : m4_10_sum[12]));
    logic signed [17:0] hold4_11;
    always_ff @(posedge clk) begin hold4_11 <= s3[11]; s4[11] <= hold4_11; end
    logic signed [17:0] hold4_12;
    always_ff @(posedge clk) begin hold4_12 <= s3[12]; s4[12] <= hold4_12; end
    (* use_dsp = "yes" *) logic signed [30:0] m4_13a;
    always_ff @(posedge clk) m4_13a <= s3[13] * (phase[4] ? 13'sd1567 : 13'sd3135);
    (* use_dsp = "yes" *) logic signed [31:0] m4_13b;
    always_ff @(posedge clk) m4_13b <= s3[10] * (phase[4] ? -14'sd3784 : -14'sd7568);
    logic signed [30:0] m4_13_sum;
    assign m4_13_sum = m4_13a + m4_13b;
    always_ff @(posedge clk) s4[13] <= (phase[5] ? m4_13_sum[29:12] : m4_13_sum[30:13]) + 18'((phase[5] ? m4_13_sum[11] : m4_13_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m4_14a;
    always_ff @(posedge clk) m4_14a <= s3[14] * (phase[4] ? 14'sd3784 : 14'sd7568);
    (* use_dsp = "yes" *) logic signed [30:0] m4_14b;
    always_ff @(posedge clk) m4_14b <= s3[9] * (phase[4] ? 13'sd1567 : 13'sd3135);
    logic signed [30:0] m4_14_sum;
    assign m4_14_sum = m4_14a + m4_14b;
    always_ff @(posedge clk) s4[14] <= (phase[5] ? m4_14_sum[29:12] : m4_14_sum[30:13]) + 18'((phase[5] ? m4_14_sum[11] : m4_14_sum[12]));
    logic signed [17:0] hold4_15;
    always_ff @(posedge clk) begin hold4_15 <= s3[15]; s4[15] <= hold4_15; end
    logic signed [17:0] s5 [0:15];
    logic signed [17:0] hold5_0;
    always_ff @(posedge clk) begin hold5_0 <= s4[0]; s5[0] <= hold5_0; end
    logic signed [17:0] hold5_1;
    always_ff @(posedge clk) begin hold5_1 <= s4[1]; s5[1] <= hold5_1; end
    logic signed [17:0] hold5_2;
    always_ff @(posedge clk) begin hold5_2 <= s4[2]; s5[2] <= hold5_2; end
    logic signed [17:0] hold5_3;
    always_ff @(posedge clk) begin hold5_3 <= s4[3]; s5[3] <= hold5_3; end
    (* use_dsp = "yes" *) logic signed [29:0] m5_4a;
    always_ff @(posedge clk) m5_4a <= s4[4] * (phase[6] ? 12'sd799 : 12'sd1598);
    (* use_dsp = "yes" *) logic signed [31:0] m5_4b;
    always_ff @(posedge clk) m5_4b <= s4[7] * (phase[6] ? 14'sd4017 : 14'sd8035);
    logic signed [30:0] m5_4_sum;
    assign m5_4_sum = m5_4a + m5_4b;
    always_ff @(posedge clk) s5[4] <= (phase[7] ? m5_4_sum[29:12] : m5_4_sum[30:13]) + 18'((phase[7] ? m5_4_sum[11] : m5_4_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m5_5a;
    always_ff @(posedge clk) m5_5a <= s4[5] * (phase[6] ? 14'sd3406 : 14'sd6811);
    (* use_dsp = "yes" *) logic signed [31:0] m5_5b;
    always_ff @(posedge clk) m5_5b <= s4[6] * (phase[6] ? 14'sd2276 : 14'sd4551);
    logic signed [30:0] m5_5_sum;
    assign m5_5_sum = m5_5a + m5_5b;
    always_ff @(posedge clk) s5[5] <= (phase[7] ? m5_5_sum[29:12] : m5_5_sum[30:13]) + 18'((phase[7] ? m5_5_sum[11] : m5_5_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m5_6a;
    always_ff @(posedge clk) m5_6a <= s4[6] * (phase[6] ? 14'sd3406 : 14'sd6811);
    (* use_dsp = "yes" *) logic signed [31:0] m5_6b;
    always_ff @(posedge clk) m5_6b <= s4[5] * (phase[6] ? -14'sd2276 : -14'sd4551);
    logic signed [30:0] m5_6_sum;
    assign m5_6_sum = m5_6a + m5_6b;
    always_ff @(posedge clk) s5[6] <= (phase[7] ? m5_6_sum[29:12] : m5_6_sum[30:13]) + 18'((phase[7] ? m5_6_sum[11] : m5_6_sum[12]));
    (* use_dsp = "yes" *) logic signed [29:0] m5_7a;
    always_ff @(posedge clk) m5_7a <= s4[7] * (phase[6] ? 12'sd799 : 12'sd1598);
    (* use_dsp = "yes" *) logic signed [31:0] m5_7b;
    always_ff @(posedge clk) m5_7b <= s4[4] * (phase[6] ? -14'sd4017 : -14'sd8035);
    logic signed [30:0] m5_7_sum;
    assign m5_7_sum = m5_7a + m5_7b;
    always_ff @(posedge clk) s5[7] <= (phase[7] ? m5_7_sum[29:12] : m5_7_sum[30:13]) + 18'((phase[7] ? m5_7_sum[11] : m5_7_sum[12]));
    logic signed [17:0] hold5_8;
    always_ff @(posedge clk) begin hold5_8 <= s4[8] + s4[9]; s5[8] <= hold5_8; end
    logic signed [17:0] hold5_9;
    always_ff @(posedge clk) begin hold5_9 <= s4[8] - s4[9]; s5[9] <= hold5_9; end
    logic signed [17:0] hold5_10;
    always_ff @(posedge clk) begin hold5_10 <= s4[11] - s4[10]; s5[10] <= hold5_10; end
    logic signed [17:0] hold5_11;
    always_ff @(posedge clk) begin hold5_11 <= s4[11] + s4[10]; s5[11] <= hold5_11; end
    logic signed [17:0] hold5_12;
    always_ff @(posedge clk) begin hold5_12 <= s4[12] + s4[13]; s5[12] <= hold5_12; end
    logic signed [17:0] hold5_13;
    always_ff @(posedge clk) begin hold5_13 <= s4[12] - s4[13]; s5[13] <= hold5_13; end
    logic signed [17:0] hold5_14;
    always_ff @(posedge clk) begin hold5_14 <= s4[15] - s4[14]; s5[14] <= hold5_14; end
    logic signed [17:0] hold5_15;
    always_ff @(posedge clk) begin hold5_15 <= s4[15] + s4[14]; s5[15] <= hold5_15; end
    logic signed [17:0] s6 [0:15];
    logic signed [17:0] hold6_0;
    always_ff @(posedge clk) begin hold6_0 <= s5[0]; s6[0] <= hold6_0; end
    logic signed [17:0] hold6_1;
    always_ff @(posedge clk) begin hold6_1 <= s5[1]; s6[1] <= hold6_1; end
    logic signed [17:0] hold6_2;
    always_ff @(posedge clk) begin hold6_2 <= s5[2]; s6[2] <= hold6_2; end
    logic signed [17:0] hold6_3;
    always_ff @(posedge clk) begin hold6_3 <= s5[3]; s6[3] <= hold6_3; end
    logic signed [17:0] hold6_4;
    always_ff @(posedge clk) begin hold6_4 <= s5[4]; s6[4] <= hold6_4; end
    logic signed [17:0] hold6_5;
    always_ff @(posedge clk) begin hold6_5 <= s5[5]; s6[5] <= hold6_5; end
    logic signed [17:0] hold6_6;
    always_ff @(posedge clk) begin hold6_6 <= s5[6]; s6[6] <= hold6_6; end
    logic signed [17:0] hold6_7;
    always_ff @(posedge clk) begin hold6_7 <= s5[7]; s6[7] <= hold6_7; end
    (* use_dsp = "yes" *) logic signed [28:0] m6_8a;
    always_ff @(posedge clk) m6_8a <= s5[8] * (phase[8] ? 11'sd401 : 11'sd803);
    (* use_dsp = "yes" *) logic signed [31:0] m6_8b;
    always_ff @(posedge clk) m6_8b <= s5[15] * (phase[8] ? 14'sd4076 : 14'sd8153);
    logic signed [30:0] m6_8_sum;
    assign m6_8_sum = m6_8a + m6_8b;
    always_ff @(posedge clk) s6[8] <= (phase[9] ? m6_8_sum[29:12] : m6_8_sum[30:13]) + 18'((phase[9] ? m6_8_sum[11] : m6_8_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m6_9a;
    always_ff @(posedge clk) m6_9a <= s5[9] * (phase[8] ? 14'sd3166 : 14'sd6333);
    (* use_dsp = "yes" *) logic signed [31:0] m6_9b;
    always_ff @(posedge clk) m6_9b <= s5[14] * (phase[8] ? 14'sd2598 : 14'sd5197);
    logic signed [30:0] m6_9_sum;
    assign m6_9_sum = m6_9a + m6_9b;
    always_ff @(posedge clk) s6[9] <= (phase[9] ? m6_9_sum[29:12] : m6_9_sum[30:13]) + 18'((phase[9] ? m6_9_sum[11] : m6_9_sum[12]));
    (* use_dsp = "yes" *) logic signed [30:0] m6_10a;
    always_ff @(posedge clk) m6_10a <= s5[10] * (phase[8] ? 13'sd1931 : 13'sd3862);
    (* use_dsp = "yes" *) logic signed [31:0] m6_10b;
    always_ff @(posedge clk) m6_10b <= s5[13] * (phase[8] ? 14'sd3612 : 14'sd7225);
    logic signed [30:0] m6_10_sum;
    assign m6_10_sum = m6_10a + m6_10b;
    always_ff @(posedge clk) s6[10] <= (phase[9] ? m6_10_sum[29:12] : m6_10_sum[30:13]) + 18'((phase[9] ? m6_10_sum[11] : m6_10_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m6_11a;
    always_ff @(posedge clk) m6_11a <= s5[11] * (phase[8] ? 14'sd3920 : 14'sd7839);
    (* use_dsp = "yes" *) logic signed [30:0] m6_11b;
    always_ff @(posedge clk) m6_11b <= s5[12] * (phase[8] ? 13'sd1189 : 13'sd2378);
    logic signed [30:0] m6_11_sum;
    assign m6_11_sum = m6_11a + m6_11b;
    always_ff @(posedge clk) s6[11] <= (phase[9] ? m6_11_sum[29:12] : m6_11_sum[30:13]) + 18'((phase[9] ? m6_11_sum[11] : m6_11_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m6_12a;
    always_ff @(posedge clk) m6_12a <= s5[12] * (phase[8] ? 14'sd3920 : 14'sd7839);
    (* use_dsp = "yes" *) logic signed [30:0] m6_12b;
    always_ff @(posedge clk) m6_12b <= s5[11] * (phase[8] ? -13'sd1189 : -13'sd2378);
    logic signed [30:0] m6_12_sum;
    assign m6_12_sum = m6_12a + m6_12b;
    always_ff @(posedge clk) s6[12] <= (phase[9] ? m6_12_sum[29:12] : m6_12_sum[30:13]) + 18'((phase[9] ? m6_12_sum[11] : m6_12_sum[12]));
    (* use_dsp = "yes" *) logic signed [30:0] m6_13a;
    always_ff @(posedge clk) m6_13a <= s5[13] * (phase[8] ? 13'sd1931 : 13'sd3862);
    (* use_dsp = "yes" *) logic signed [31:0] m6_13b;
    always_ff @(posedge clk) m6_13b <= s5[10] * (phase[8] ? -14'sd3612 : -14'sd7225);
    logic signed [30:0] m6_13_sum;
    assign m6_13_sum = m6_13a + m6_13b;
    always_ff @(posedge clk) s6[13] <= (phase[9] ? m6_13_sum[29:12] : m6_13_sum[30:13]) + 18'((phase[9] ? m6_13_sum[11] : m6_13_sum[12]));
    (* use_dsp = "yes" *) logic signed [31:0] m6_14a;
    always_ff @(posedge clk) m6_14a <= s5[14] * (phase[8] ? 14'sd3166 : 14'sd6333);
    (* use_dsp = "yes" *) logic signed [31:0] m6_14b;
    always_ff @(posedge clk) m6_14b <= s5[9] * (phase[8] ? -14'sd2598 : -14'sd5197);
    logic signed [30:0] m6_14_sum;
    assign m6_14_sum = m6_14a + m6_14b;
    always_ff @(posedge clk) s6[14] <= (phase[9] ? m6_14_sum[29:12] : m6_14_sum[30:13]) + 18'((phase[9] ? m6_14_sum[11] : m6_14_sum[12]));
    (* use_dsp = "yes" *) logic signed [28:0] m6_15a;
    always_ff @(posedge clk) m6_15a <= s5[15] * (phase[8] ? 11'sd401 : 11'sd803);
    (* use_dsp = "yes" *) logic signed [31:0] m6_15b;
    always_ff @(posedge clk) m6_15b <= s5[8] * (phase[8] ? -14'sd4076 : -14'sd8153);
    logic signed [30:0] m6_15_sum;
    assign m6_15_sum = m6_15a + m6_15b;
    always_ff @(posedge clk) s6[15] <= (phase[9] ? m6_15_sum[29:12] : m6_15_sum[30:13]) + 18'((phase[9] ? m6_15_sum[11] : m6_15_sum[12]));
    logic signed [17:0] s7 [0:15];
    always_ff @(posedge clk) s7[0] <= s6[0];
    always_ff @(posedge clk) s7[1] <= s6[8];
    always_ff @(posedge clk) s7[2] <= s6[4];
    always_ff @(posedge clk) s7[3] <= s6[12];
    always_ff @(posedge clk) s7[4] <= s6[2];
    always_ff @(posedge clk) s7[5] <= s6[10];
    always_ff @(posedge clk) s7[6] <= s6[6];
    always_ff @(posedge clk) s7[7] <= s6[14];
    always_ff @(posedge clk) s7[8] <= s6[1];
    always_ff @(posedge clk) s7[9] <= s6[9];
    always_ff @(posedge clk) s7[10] <= s6[5];
    always_ff @(posedge clk) s7[11] <= s6[13];
    always_ff @(posedge clk) s7[12] <= s6[3];
    always_ff @(posedge clk) s7[13] <= s6[11];
    always_ff @(posedge clk) s7[14] <= s6[7];
    always_ff @(posedge clk) s7[15] <= s6[15];
    logic [11:0] valid_pipe;
    always_ff @(posedge clk) begin
        if (reset) valid_pipe <= 0;
        else valid_pipe <= {valid_pipe[10:0], in_valid};
    end
    assign out_valid = valid_pipe[11];
    assign result = s7;
endmodule
