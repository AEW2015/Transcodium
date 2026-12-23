`timescale 1ns/1ps
// Specialization of quality90/worker.sv for key and zero-motion inter input.
// stage.py inserts the same Q80 transforms, constants and pipeline control.
module last_worker #(parameter int QINDEX=80, parameter int STREAM_ID=0) (
    input logic [3:0] aq_mode,
    input logic inter, active_event, coarse, output logic changed,
    input logic [127:0] previous [0:15],
    output logic [127:0] updated,
    output logic [3:0] update_x,
    output logic update_valid,
    input logic clk, reset, start_valid, chroma,
    output logic start_ready,
    input logic [63:0] uv_samples,
    output logic [63:0] uv_updated,
    input logic [7:0] dc_pixel,
    input logic row_valid,
    input logic [127:0] pixels,
    output logic level_valid,
    input logic level_ready,
    output logic [287:0] level_values,
    output logic result_valid,
    output logic [11:0] bottom_sum, right_sum,
    input logic [3:0] rate_diagonal,
    output logic f_request, f_row, i_request,
    input logic f_ready, f_out, i_ready, i_out, q_out,
    output logic signed [17:0] f_data [0:15], i_data [0:15],
    input logic signed [17:0] f_result [0:15], i_result [0:15],
    input logic signed [17:0] q_level [0:7], q_dequant [0:7],
    output logic [8:0] q_cutoff [0:7],
    output logic q_dc
);
    typedef enum logic [3:0] {IDLE, LOAD, COLUMN, ROW_PASS, INVERSE, AVERAGE,
                              EMIT, COMMIT, RESULT, REF_ROW, REF_COL} state_t;
    state_t state;
    // The queue regenerates the seven zero rows of every chroma plane.
    wire [3:0] last = chroma ? 4'd0 : 4'd15;
    logic [3:0] load_y, store_y_neg;
    logic [143:0] src_q;
    logic store;
    always_ff @(posedge clk) begin
        store <= !reset && row_valid;
        for (int x=0; x<16; x++) begin
            // Memory is column-major. Select a row for the source transpose.
            src_q[9*x+:9] <= {1'b0,pixels[8*x+:8]} -
                {1'b0,(inter ? previous[x][load_y*8+:8] : dc_pixel)};
        end
        store_y_neg <= -load_y;
    end

    // Two coefficients, one address. Register both the data and the mode.
    // Bits 39:20 are the Q160 page, bits 19:0 are the lane's fine page.
    (* syn_romstyle = "block_rom", syn_ramstyle = "block_ram", rom_style = "block" *)
    logic [39:0] chroma_levels [0:511];
    initial begin
        chroma_levels[0] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
        chroma_levels[1] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
        chroma_levels[2] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
        chroma_levels[3] = {20'h00404, (QINDEX == 96 ? 20'h00803 : QINDEX == 120 ? 20'h00804 : QINDEX == 112 ? 20'h00804 : 20'h00c04)};
        chroma_levels[4] = {20'h00404, (QINDEX == 96 ? 20'h00c04 : QINDEX == 120 ? 20'h00804 : QINDEX == 112 ? 20'h00804 : 20'h01005)};
        chroma_levels[5] = {20'h00404, (QINDEX == 96 ? 20'h01005 : QINDEX == 120 ? 20'h00c06 : QINDEX == 112 ? 20'h00c05 : 20'h01005)};
        chroma_levels[6] = {20'h00807, (QINDEX == 96 ? 20'h01005 : QINDEX == 120 ? 20'h00c06 : QINDEX == 112 ? 20'h00c05 : 20'h01406)};
        chroma_levels[7] = {20'h00807, (QINDEX == 96 ? 20'h01407 : QINDEX == 120 ? 20'h01008 : QINDEX == 112 ? 20'h01007 : 20'h01807)};
        chroma_levels[8] = {20'h00807, (QINDEX == 96 ? 20'h01808 : QINDEX == 120 ? 20'h01008 : QINDEX == 112 ? 20'h01409 : 20'h01c08)};
        chroma_levels[9] = {20'h00c0b, (QINDEX == 96 ? 20'h01c0a : QINDEX == 120 ? 20'h0140a : QINDEX == 112 ? 20'h01409 : 20'h02009)};
        chroma_levels[10] = {20'h00c0b, (QINDEX == 96 ? 20'h01c0a : QINDEX == 120 ? 20'h0140a : QINDEX == 112 ? 20'h0180a : 20'h0240a)};
        chroma_levels[11] = {20'h00c0b, (QINDEX == 96 ? 20'h0200b : QINDEX == 120 ? 20'h0180c : QINDEX == 112 ? 20'h0180a : 20'h0280c)};
        chroma_levels[12] = {20'h00c0b, (QINDEX == 96 ? 20'h0240c : QINDEX == 120 ? 20'h0180c : QINDEX == 112 ? 20'h01c0c : 20'h0280c)};
        chroma_levels[13] = {20'h0100e, (QINDEX == 96 ? 20'h0280e : QINDEX == 120 ? 20'h01c0e : QINDEX == 112 ? 20'h01c0c : 20'h02c0d)};
        chroma_levels[14] = {20'h0100e, (QINDEX == 96 ? 20'h0280e : QINDEX == 120 ? 20'h01c0e : QINDEX == 112 ? 20'h0200e : 20'h0300e)};
        chroma_levels[15] = {20'h0100e, (QINDEX == 96 ? 20'h02c0f : QINDEX == 120 ? 20'h0200f : QINDEX == 112 ? 20'h02410 : 20'h0340f)};
        chroma_levels[16] = {20'h01411, (QINDEX == 96 ? 20'h03010 : QINDEX == 120 ? 20'h0200f : QINDEX == 112 ? 20'h02410 : 20'h03810)};
        chroma_levels[17] = {20'h01411, (QINDEX == 96 ? 20'h03412 : QINDEX == 120 ? 20'h02411 : QINDEX == 112 ? 20'h02811 : 20'h03c11)};
        chroma_levels[18] = {20'h01411, (QINDEX == 96 ? 20'h03412 : QINDEX == 120 ? 20'h02411 : QINDEX == 112 ? 20'h02811 : 20'h04013)};
        chroma_levels[19] = {20'h01411, (QINDEX == 96 ? 20'h03813 : QINDEX == 120 ? 20'h02813 : QINDEX == 112 ? 20'h02c13 : 20'h04013)};
        chroma_levels[20] = {20'h01815, (QINDEX == 96 ? 20'h03c14 : QINDEX == 120 ? 20'h02813 : QINDEX == 112 ? 20'h03015 : 20'h04414)};
        chroma_levels[21] = {20'h01815, (QINDEX == 96 ? 20'h03c14 : QINDEX == 120 ? 20'h02c15 : QINDEX == 112 ? 20'h03015 : 20'h04815)};
        chroma_levels[22] = {20'h01815, (QINDEX == 96 ? 20'h04016 : QINDEX == 120 ? 20'h02c15 : QINDEX == 112 ? 20'h03417 : 20'h04c16)};
        chroma_levels[23] = {20'h01c18, (QINDEX == 96 ? 20'h04417 : QINDEX == 120 ? 20'h03017 : QINDEX == 112 ? 20'h03417 : 20'h05017)};
        chroma_levels[24] = {20'h01c18, (QINDEX == 96 ? 20'h04819 : QINDEX == 120 ? 20'h03017 : QINDEX == 112 ? 20'h03818 : 20'h05418)};
        chroma_levels[25] = {20'h01c18, (QINDEX == 96 ? 20'h04819 : QINDEX == 120 ? 20'h03419 : QINDEX == 112 ? 20'h03818 : 20'h05819)};
        chroma_levels[26] = {20'h01c18, (QINDEX == 96 ? 20'h04c1a : QINDEX == 120 ? 20'h03419 : QINDEX == 112 ? 20'h03c1a : 20'h05819)};
        chroma_levels[27] = {20'h0201c, (QINDEX == 96 ? 20'h0501b : QINDEX == 120 ? 20'h0381b : QINDEX == 112 ? 20'h0401c : 20'h05c1b)};
        chroma_levels[28] = {20'h0201c, (QINDEX == 96 ? 20'h0541d : QINDEX == 120 ? 20'h03c1d : QINDEX == 112 ? 20'h0401c : 20'h0601c)};
        chroma_levels[29] = {20'h0201c, (QINDEX == 96 ? 20'h0541d : QINDEX == 120 ? 20'h03c1d : QINDEX == 112 ? 20'h0441e : 20'h0641d)};
        chroma_levels[30] = {20'h0241f, (QINDEX == 96 ? 20'h0581e : QINDEX == 120 ? 20'h0401f : QINDEX == 112 ? 20'h0441e : 20'h0681e)};
        chroma_levels[31] = {20'h0241f, (QINDEX == 96 ? 20'h05c1f : QINDEX == 120 ? 20'h0401f : QINDEX == 112 ? 20'h0481f : 20'h06c1f)};
        chroma_levels[32] = {20'h0241f, (QINDEX == 96 ? 20'h06021 : QINDEX == 120 ? 20'h04421 : QINDEX == 112 ? 20'h0481f : 20'h07020)};
        chroma_levels[33] = {20'h0241f, (QINDEX == 96 ? 20'h06021 : QINDEX == 120 ? 20'h04421 : QINDEX == 112 ? 20'h04c21 : 20'h07422)};
        chroma_levels[34] = {20'h02823, (QINDEX == 96 ? 20'h06422 : QINDEX == 120 ? 20'h04823 : QINDEX == 112 ? 20'h05023 : 20'h07422)};
        chroma_levels[35] = {20'h02823, (QINDEX == 96 ? 20'h06823 : QINDEX == 120 ? 20'h04823 : QINDEX == 112 ? 20'h05023 : 20'h07823)};
        chroma_levels[36] = {20'h02823, (QINDEX == 96 ? 20'h06c25 : QINDEX == 120 ? 20'h04c25 : QINDEX == 112 ? 20'h05424 : 20'h07c24)};
        chroma_levels[37] = {20'h02c26, (QINDEX == 96 ? 20'h06c25 : QINDEX == 120 ? 20'h04c25 : QINDEX == 112 ? 20'h05424 : 20'h08025)};
        chroma_levels[38] = {20'h02c26, (QINDEX == 96 ? 20'h07026 : QINDEX == 120 ? 20'h05026 : QINDEX == 112 ? 20'h05826 : 20'h08426)};
        chroma_levels[39] = {20'h02c26, (QINDEX == 96 ? 20'h07427 : QINDEX == 120 ? 20'h05026 : QINDEX == 112 ? 20'h05c28 : 20'h08827)};
        chroma_levels[40] = {20'h02c26, (QINDEX == 96 ? 20'h07427 : QINDEX == 120 ? 20'h05428 : QINDEX == 112 ? 20'h05c28 : 20'h08c29)};
        chroma_levels[41] = {20'h0302a, (QINDEX == 96 ? 20'h07829 : QINDEX == 120 ? 20'h05428 : QINDEX == 112 ? 20'h0602a : 20'h08c29)};
        chroma_levels[42] = {20'h0302a, (QINDEX == 96 ? 20'h07c2a : QINDEX == 120 ? 20'h0582a : QINDEX == 112 ? 20'h0602a : 20'h0902a)};
        chroma_levels[43] = {20'h0302a, (QINDEX == 96 ? 20'h0802c : QINDEX == 120 ? 20'h0582a : QINDEX == 112 ? 20'h0642b : 20'h0942b)};
        chroma_levels[44] = {20'h0342d, (QINDEX == 96 ? 20'h0802c : QINDEX == 120 ? 20'h05c2c : QINDEX == 112 ? 20'h0642b : 20'h0982c)};
        chroma_levels[45] = {20'h0342d, (QINDEX == 96 ? 20'h0842d : QINDEX == 120 ? 20'h05c2c : QINDEX == 112 ? 20'h0682d : 20'h09c2d)};
        chroma_levels[46] = {20'h0342d, (QINDEX == 96 ? 20'h0882e : QINDEX == 120 ? 20'h0602e : QINDEX == 112 ? 20'h06c2f : 20'h0a02e)};
        chroma_levels[47] = {20'h0342d, (QINDEX == 96 ? 20'h08c30 : QINDEX == 120 ? 20'h0602e : QINDEX == 112 ? 20'h06c2f : 20'h0a42f)};
        chroma_levels[48] = {20'h03831, (QINDEX == 96 ? 20'h08c30 : QINDEX == 120 ? 20'h06430 : QINDEX == 112 ? 20'h07031 : 20'h0a42f)};
        chroma_levels[49] = {20'h03831, (QINDEX == 96 ? 20'h09031 : QINDEX == 120 ? 20'h06430 : QINDEX == 112 ? 20'h07031 : 20'h0a831)};
        chroma_levels[50] = {20'h03831, (QINDEX == 96 ? 20'h09432 : QINDEX == 120 ? 20'h06832 : QINDEX == 112 ? 20'h07432 : 20'h0ac32)};
        chroma_levels[51] = {20'h03c34, (QINDEX == 96 ? 20'h09432 : QINDEX == 120 ? 20'h06832 : QINDEX == 112 ? 20'h07432 : 20'h0b033)};
        chroma_levels[52] = {20'h03c34, (QINDEX == 96 ? 20'h09834 : QINDEX == 120 ? 20'h06c34 : QINDEX == 112 ? 20'h07834 : 20'h0b434)};
        chroma_levels[53] = {20'h03c34, (QINDEX == 96 ? 20'h09c35 : QINDEX == 120 ? 20'h07036 : QINDEX == 112 ? 20'h07c36 : 20'h0b835)};
        chroma_levels[54] = {20'h03c34, (QINDEX == 96 ? 20'h0a036 : QINDEX == 120 ? 20'h07036 : QINDEX == 112 ? 20'h07c36 : 20'h0bc36)};
        chroma_levels[55] = {20'h04038, (QINDEX == 96 ? 20'h0a036 : QINDEX == 120 ? 20'h07438 : QINDEX == 112 ? 20'h08038 : 20'h0c038)};
        chroma_levels[56] = {20'h04038, (QINDEX == 96 ? 20'h0a438 : QINDEX == 120 ? 20'h07438 : QINDEX == 112 ? 20'h08038 : 20'h0c038)};
        chroma_levels[57] = {20'h04038, (QINDEX == 96 ? 20'h0a839 : QINDEX == 120 ? 20'h0783a : QINDEX == 112 ? 20'h08439 : 20'h0c439)};
        chroma_levels[58] = {20'h0443b, (QINDEX == 96 ? 20'h0ac3a : QINDEX == 120 ? 20'h0783a : QINDEX == 112 ? 20'h08439 : 20'h0c83a)};
        chroma_levels[59] = {20'h0443b, (QINDEX == 96 ? 20'h0ac3a : QINDEX == 120 ? 20'h07c3c : QINDEX == 112 ? 20'h0883b : 20'h0cc3b)};
        chroma_levels[60] = {20'h0443b, (QINDEX == 96 ? 20'h0b03c : QINDEX == 120 ? 20'h07c3c : QINDEX == 112 ? 20'h08c3d : 20'h0d03c)};
        chroma_levels[61] = {20'h0443b, (QINDEX == 96 ? 20'h0b43d : QINDEX == 120 ? 20'h0803e : QINDEX == 112 ? 20'h08c3d : 20'h0d43d)};
        chroma_levels[62] = {20'h0483f, (QINDEX == 96 ? 20'h0b83f : QINDEX == 120 ? 20'h0803e : QINDEX == 112 ? 20'h0903e : 20'h0d83e)};
        chroma_levels[63] = {20'h0483f, (QINDEX == 96 ? 20'h0b83f : QINDEX == 120 ? 20'h0843f : QINDEX == 112 ? 20'h0903e : 20'h0d83e)};
        chroma_levels[64] = {20'h0483f, (QINDEX == 96 ? 20'h0bc40 : QINDEX == 120 ? 20'h0843f : QINDEX == 112 ? 20'h09440 : 20'h0dc40)};
        chroma_levels[65] = {20'h04c42, (QINDEX == 96 ? 20'h0c041 : QINDEX == 120 ? 20'h08841 : QINDEX == 112 ? 20'h09440 : 20'h0e041)};
        chroma_levels[66] = {20'h04c42, (QINDEX == 96 ? 20'h0c443 : QINDEX == 120 ? 20'h08841 : QINDEX == 112 ? 20'h09842 : 20'h0e442)};
        chroma_levels[67] = {20'h04c42, (QINDEX == 96 ? 20'h0c443 : QINDEX == 120 ? 20'h08c43 : QINDEX == 112 ? 20'h09c44 : 20'h0e843)};
        chroma_levels[68] = {20'h04c42, (QINDEX == 96 ? 20'h0c844 : QINDEX == 120 ? 20'h08c43 : QINDEX == 112 ? 20'h09c44 : 20'h0ec44)};
        chroma_levels[69] = {20'h05046, (QINDEX == 96 ? 20'h0cc45 : QINDEX == 120 ? 20'h09045 : QINDEX == 112 ? 20'h0a045 : 20'h0f045)};
        chroma_levels[70] = {20'h05046, (QINDEX == 96 ? 20'h0cc45 : QINDEX == 120 ? 20'h09045 : QINDEX == 112 ? 20'h0a045 : 20'h0f447)};
        chroma_levels[71] = {20'h05046, (QINDEX == 96 ? 20'h0d047 : QINDEX == 120 ? 20'h09447 : QINDEX == 112 ? 20'h0a447 : 20'h0f447)};
        chroma_levels[72] = {20'h05449, (QINDEX == 96 ? 20'h0d448 : QINDEX == 120 ? 20'h09447 : QINDEX == 112 ? 20'h0a849 : 20'h0f848)};
        chroma_levels[73] = {20'h05449, (QINDEX == 96 ? 20'h0d849 : QINDEX == 120 ? 20'h09849 : QINDEX == 112 ? 20'h0a849 : 20'h0fc49)};
        chroma_levels[74] = {20'h05449, (QINDEX == 96 ? 20'h0d849 : QINDEX == 120 ? 20'h09849 : QINDEX == 112 ? 20'h0ac4b : 20'h1004a)};
        chroma_levels[75] = {20'h05449, (QINDEX == 96 ? 20'h0dc4b : QINDEX == 120 ? 20'h09c4b : QINDEX == 112 ? 20'h0ac4b : 20'h1044b)};
        chroma_levels[76] = {20'h0584d, (QINDEX == 96 ? 20'h0e04c : QINDEX == 120 ? 20'h09c4b : QINDEX == 112 ? 20'h0b04c : 20'h1084c)};
        chroma_levels[77] = {20'h0584d, (QINDEX == 96 ? 20'h0e44d : QINDEX == 120 ? 20'h0a04d : QINDEX == 112 ? 20'h0b04c : 20'h10c4d)};
        chroma_levels[78] = {20'h0584d, (QINDEX == 96 ? 20'h0e44d : QINDEX == 120 ? 20'h0a44f : QINDEX == 112 ? 20'h0b44e : 20'h10c4d)};
        chroma_levels[79] = {20'h05c50, (QINDEX == 96 ? 20'h0e84f : QINDEX == 120 ? 20'h0a44f : QINDEX == 112 ? 20'h0b850 : 20'h1104f)};
        chroma_levels[80] = {20'h05c50, (QINDEX == 96 ? 20'h0ec50 : QINDEX == 120 ? 20'h0a851 : QINDEX == 112 ? 20'h0b850 : 20'h11450)};
        chroma_levels[81] = {20'h05c50, (QINDEX == 96 ? 20'h0f052 : QINDEX == 120 ? 20'h0a851 : QINDEX == 112 ? 20'h0bc52 : 20'h11851)};
        chroma_levels[82] = {20'h05c50, (QINDEX == 96 ? 20'h0f052 : QINDEX == 120 ? 20'h0ac53 : QINDEX == 112 ? 20'h0bc52 : 20'h11c52)};
        chroma_levels[83] = {20'h06054, (QINDEX == 96 ? 20'h0f453 : QINDEX == 120 ? 20'h0ac53 : QINDEX == 112 ? 20'h0c053 : 20'h12053)};
        chroma_levels[84] = {20'h06054, (QINDEX == 96 ? 20'h0f854 : QINDEX == 120 ? 20'h0b055 : QINDEX == 112 ? 20'h0c053 : 20'h12454)};
        chroma_levels[85] = {20'h06054, (QINDEX == 96 ? 20'h0fc56 : QINDEX == 120 ? 20'h0b055 : QINDEX == 112 ? 20'h0c455 : 20'h12454)};
        chroma_levels[86] = {20'h06457, (QINDEX == 96 ? 20'h0fc56 : QINDEX == 120 ? 20'h0b457 : QINDEX == 112 ? 20'h0c857 : 20'h12856)};
        chroma_levels[87] = {20'h06457, (QINDEX == 96 ? 20'h10057 : QINDEX == 120 ? 20'h0b457 : QINDEX == 112 ? 20'h0c857 : 20'h12c57)};
        chroma_levels[88] = {20'h06457, (QINDEX == 96 ? 20'h10458 : QINDEX == 120 ? 20'h0b858 : QINDEX == 112 ? 20'h0cc58 : 20'h13058)};
        chroma_levels[89] = {20'h06457, (QINDEX == 96 ? 20'h10458 : QINDEX == 120 ? 20'h0b858 : QINDEX == 112 ? 20'h0cc58 : 20'h13459)};
        chroma_levels[90] = {20'h0685b, (QINDEX == 96 ? 20'h1085a : QINDEX == 120 ? 20'h0bc5a : QINDEX == 112 ? 20'h0d05a : 20'h1385a)};
        chroma_levels[91] = {20'h0685b, (QINDEX == 96 ? 20'h10c5b : QINDEX == 120 ? 20'h0bc5a : QINDEX == 112 ? 20'h0d05a : 20'h13c5b)};
        chroma_levels[92] = {20'h0685b, (QINDEX == 96 ? 20'h1105c : QINDEX == 120 ? 20'h0c05c : QINDEX == 112 ? 20'h0d45c : 20'h1405d)};
        chroma_levels[93] = {20'h06c5e, (QINDEX == 96 ? 20'h1105c : QINDEX == 120 ? 20'h0c05c : QINDEX == 112 ? 20'h0d85e : 20'h1405d)};
        chroma_levels[94] = {20'h06c5e, (QINDEX == 96 ? 20'h1145e : QINDEX == 120 ? 20'h0c45e : QINDEX == 112 ? 20'h0d85e : 20'h1445e)};
        chroma_levels[95] = {20'h06c5e, (QINDEX == 96 ? 20'h1185f : QINDEX == 120 ? 20'h0c45e : QINDEX == 112 ? 20'h0dc5f : 20'h1485f)};
        chroma_levels[96] = {20'h06c5e, (QINDEX == 96 ? 20'h11c61 : QINDEX == 120 ? 20'h0c860 : QINDEX == 112 ? 20'h0dc5f : 20'h14c60)};
        chroma_levels[97] = {20'h07062, (QINDEX == 96 ? 20'h11c61 : QINDEX == 120 ? 20'h0c860 : QINDEX == 112 ? 20'h0e061 : 20'h15061)};
        chroma_levels[98] = {20'h07062, (QINDEX == 96 ? 20'h12062 : QINDEX == 120 ? 20'h0cc62 : QINDEX == 112 ? 20'h0e061 : 20'h15462)};
        chroma_levels[99] = {20'h07062, (QINDEX == 96 ? 20'h12463 : QINDEX == 120 ? 20'h0cc62 : QINDEX == 112 ? 20'h0e463 : 20'h15863)};
        chroma_levels[100] = {20'h07465, (QINDEX == 96 ? 20'h12865 : QINDEX == 120 ? 20'h0d064 : QINDEX == 112 ? 20'h0e865 : 20'h15863)};
        chroma_levels[101] = {20'h07465, (QINDEX == 96 ? 20'h12865 : QINDEX == 120 ? 20'h0d064 : QINDEX == 112 ? 20'h0e865 : 20'h15c65)};
        chroma_levels[102] = {20'h07465, (QINDEX == 96 ? 20'h12c66 : QINDEX == 120 ? 20'h0d466 : QINDEX == 112 ? 20'h0ec66 : 20'h16066)};
        chroma_levels[103] = {20'h07465, (QINDEX == 96 ? 20'h13067 : QINDEX == 120 ? 20'h0d868 : QINDEX == 112 ? 20'h0ec66 : 20'h16467)};
        chroma_levels[104] = {20'h07869, (QINDEX == 96 ? 20'h13469 : QINDEX == 120 ? 20'h0d868 : QINDEX == 112 ? 20'h0f068 : 20'h16868)};
        chroma_levels[105] = {20'h07869, (QINDEX == 96 ? 20'h13469 : QINDEX == 120 ? 20'h0dc6a : QINDEX == 112 ? 20'h0f46a : 20'h16c69)};
        chroma_levels[106] = {20'h07869, (QINDEX == 96 ? 20'h1386a : QINDEX == 120 ? 20'h0dc6a : QINDEX == 112 ? 20'h0f46a : 20'h1706a)};
        chroma_levels[107] = {20'h07c6c, (QINDEX == 96 ? 20'h13c6b : QINDEX == 120 ? 20'h0e06c : QINDEX == 112 ? 20'h0f86c : 20'h1746c)};
        chroma_levels[108] = {20'h07c6c, (QINDEX == 96 ? 20'h13c6b : QINDEX == 120 ? 20'h0e06c : QINDEX == 112 ? 20'h0f86c : 20'h1746c)};
        chroma_levels[109] = {20'h07c6c, (QINDEX == 96 ? 20'h1406d : QINDEX == 120 ? 20'h0e46e : QINDEX == 112 ? 20'h0fc6d : 20'h1786d)};
        chroma_levels[110] = {20'h07c6c, (QINDEX == 96 ? 20'h1446e : QINDEX == 120 ? 20'h0e46e : QINDEX == 112 ? 20'h0fc6d : 20'h17c6e)};
        chroma_levels[111] = {20'h08070, (QINDEX == 96 ? 20'h1486f : QINDEX == 120 ? 20'h0e86f : QINDEX == 112 ? 20'h1006f : 20'h1806f)};
        chroma_levels[112] = {20'h08070, (QINDEX == 96 ? 20'h1486f : QINDEX == 120 ? 20'h0e86f : QINDEX == 112 ? 20'h10471 : 20'h18470)};
        chroma_levels[113] = {20'h08070, (QINDEX == 96 ? 20'h14c71 : QINDEX == 120 ? 20'h0ec71 : QINDEX == 112 ? 20'h10471 : 20'h18871)};
        chroma_levels[114] = {20'h08473, (QINDEX == 96 ? 20'h15072 : QINDEX == 120 ? 20'h0ec71 : QINDEX == 112 ? 20'h10872 : 20'h18c72)};
        chroma_levels[115] = {20'h08473, (QINDEX == 96 ? 20'h15474 : QINDEX == 120 ? 20'h0f073 : QINDEX == 112 ? 20'h10872 : 20'h18c72)};
        chroma_levels[116] = {20'h08473, (QINDEX == 96 ? 20'h15474 : QINDEX == 120 ? 20'h0f073 : QINDEX == 112 ? 20'h10c74 : 20'h19074)};
        chroma_levels[117] = {20'h08473, (QINDEX == 96 ? 20'h15875 : QINDEX == 120 ? 20'h0f475 : QINDEX == 112 ? 20'h10c74 : 20'h19475)};
        chroma_levels[118] = {20'h08877, (QINDEX == 96 ? 20'h15c76 : QINDEX == 120 ? 20'h0f475 : QINDEX == 112 ? 20'h11076 : 20'h19876)};
        chroma_levels[119] = {20'h08877, (QINDEX == 96 ? 20'h16078 : QINDEX == 120 ? 20'h0f877 : QINDEX == 112 ? 20'h11478 : 20'h19c77)};
        chroma_levels[120] = {20'h08877, (QINDEX == 96 ? 20'h16078 : QINDEX == 120 ? 20'h0f877 : QINDEX == 112 ? 20'h11478 : 20'h1a078)};
        chroma_levels[121] = {20'h08c7a, (QINDEX == 96 ? 20'h16479 : QINDEX == 120 ? 20'h0fc79 : QINDEX == 112 ? 20'h11879 : 20'h1a479)};
        chroma_levels[122] = {20'h08c7a, (QINDEX == 96 ? 20'h1687a : QINDEX == 120 ? 20'h0fc79 : QINDEX == 112 ? 20'h11879 : 20'h1a87b)};
        chroma_levels[123] = {20'h08c7a, (QINDEX == 96 ? 20'h1687a : QINDEX == 120 ? 20'h1007b : QINDEX == 112 ? 20'h11c7b : 20'h1a87b)};
        chroma_levels[124] = {20'h08c7a, (QINDEX == 96 ? 20'h16c7c : QINDEX == 120 ? 20'h1007b : QINDEX == 112 ? 20'h11c7b : 20'h1ac7c)};
        chroma_levels[125] = {20'h0907d, (QINDEX == 96 ? 20'h1707d : QINDEX == 120 ? 20'h1047d : QINDEX == 112 ? 20'h1207d : 20'h1b07d)};
        chroma_levels[126] = {20'h0907d, (QINDEX == 96 ? 20'h1747e : QINDEX == 120 ? 20'h1047d : QINDEX == 112 ? 20'h1247f : 20'h1b47e)};
        chroma_levels[127] = {20'h0907d, (QINDEX == 96 ? 20'h1747e : QINDEX == 120 ? 20'h1087f : QINDEX == 112 ? 20'h1247f : 20'h1b87f)};
        chroma_levels[128] = {20'h09481, (QINDEX == 96 ? 20'h17880 : QINDEX == 120 ? 20'h10c81 : QINDEX == 112 ? 20'h12880 : 20'h1bc80)};
        chroma_levels[129] = {20'h09481, (QINDEX == 96 ? 20'h17c81 : QINDEX == 120 ? 20'h10c81 : QINDEX == 112 ? 20'h12880 : 20'h1c082)};
        chroma_levels[130] = {20'h09481, (QINDEX == 96 ? 20'h18083 : QINDEX == 120 ? 20'h11083 : QINDEX == 112 ? 20'h12c82 : 20'h1c082)};
        chroma_levels[131] = {20'h09481, (QINDEX == 96 ? 20'h18083 : QINDEX == 120 ? 20'h11083 : QINDEX == 112 ? 20'h12c82 : 20'h1c483)};
        chroma_levels[132] = {20'h09884, (QINDEX == 96 ? 20'h18484 : QINDEX == 120 ? 20'h11485 : QINDEX == 112 ? 20'h13084 : 20'h1c884)};
        chroma_levels[133] = {20'h09884, (QINDEX == 96 ? 20'h18885 : QINDEX == 120 ? 20'h11485 : QINDEX == 112 ? 20'h13486 : 20'h1cc85)};
        chroma_levels[134] = {20'h09884, (QINDEX == 96 ? 20'h18c87 : QINDEX == 120 ? 20'h11887 : QINDEX == 112 ? 20'h13486 : 20'h1d086)};
        chroma_levels[135] = {20'h09c88, (QINDEX == 96 ? 20'h18c87 : QINDEX == 120 ? 20'h11887 : QINDEX == 112 ? 20'h13887 : 20'h1d487)};
        chroma_levels[136] = {20'h09c88, (QINDEX == 96 ? 20'h19088 : QINDEX == 120 ? 20'h11c88 : QINDEX == 112 ? 20'h13887 : 20'h1d888)};
        chroma_levels[137] = {20'h09c88, (QINDEX == 96 ? 20'h19489 : QINDEX == 120 ? 20'h11c88 : QINDEX == 112 ? 20'h13c89 : 20'h1d888)};
        chroma_levels[138] = {20'h0a08b, (QINDEX == 96 ? 20'h1988b : QINDEX == 120 ? 20'h1208a : QINDEX == 112 ? 20'h1408b : 20'h1dc8a)};
        chroma_levels[139] = {20'h0a08b, (QINDEX == 96 ? 20'h1988b : QINDEX == 120 ? 20'h1208a : QINDEX == 112 ? 20'h1408b : 20'h1e08b)};
        chroma_levels[140] = {20'h0a08b, (QINDEX == 96 ? 20'h19c8c : QINDEX == 120 ? 20'h1248c : QINDEX == 112 ? 20'h1448d : 20'h1e48c)};
        chroma_levels[141] = {20'h0a08b, (QINDEX == 96 ? 20'h1a08d : QINDEX == 120 ? 20'h1248c : QINDEX == 112 ? 20'h1448d : 20'h1e88d)};
        chroma_levels[142] = {20'h0a48f, (QINDEX == 96 ? 20'h1a08d : QINDEX == 120 ? 20'h1288e : QINDEX == 112 ? 20'h1488e : 20'h1ec8e)};
        chroma_levels[143] = {20'h0a48f, (QINDEX == 96 ? 20'h1a48f : QINDEX == 120 ? 20'h1288e : QINDEX == 112 ? 20'h1488e : 20'h1f08f)};
        chroma_levels[144] = {20'h0a48f, (QINDEX == 96 ? 20'h1a890 : QINDEX == 120 ? 20'h12c90 : QINDEX == 112 ? 20'h14c90 : 20'h1f491)};
        chroma_levels[145] = {20'h0a892, (QINDEX == 96 ? 20'h1ac91 : QINDEX == 120 ? 20'h12c90 : QINDEX == 112 ? 20'h15092 : 20'h1f491)};
        chroma_levels[146] = {20'h0a892, (QINDEX == 96 ? 20'h1ac91 : QINDEX == 120 ? 20'h13092 : QINDEX == 112 ? 20'h15092 : 20'h1f892)};
        chroma_levels[147] = {20'h0a892, (QINDEX == 96 ? 20'h1b093 : QINDEX == 120 ? 20'h13092 : QINDEX == 112 ? 20'h15493 : 20'h1fc93)};
        chroma_levels[148] = {20'h0a892, (QINDEX == 96 ? 20'h1b494 : QINDEX == 120 ? 20'h13494 : QINDEX == 112 ? 20'h15493 : 20'h20094)};
        chroma_levels[149] = {20'h0ac96, (QINDEX == 96 ? 20'h1b896 : QINDEX == 120 ? 20'h13494 : QINDEX == 112 ? 20'h15895 : 20'h20495)};
        chroma_levels[150] = {20'h0ac96, (QINDEX == 96 ? 20'h1b896 : QINDEX == 120 ? 20'h13896 : QINDEX == 112 ? 20'h15895 : 20'h20896)};
        chroma_levels[151] = {20'h0ac96, (QINDEX == 96 ? 20'h1bc97 : QINDEX == 120 ? 20'h13896 : QINDEX == 112 ? 20'h15c97 : 20'h20c97)};
        chroma_levels[152] = {20'h0ac96, (QINDEX == 96 ? 20'h1c098 : QINDEX == 120 ? 20'h13c98 : QINDEX == 112 ? 20'h16099 : 20'h20c97)};
        chroma_levels[153] = {20'h0b099, (QINDEX == 96 ? 20'h1c49a : QINDEX == 120 ? 20'h13c98 : QINDEX == 112 ? 20'h16099 : 20'h21099)};
        chroma_levels[154] = {20'h0b099, (QINDEX == 96 ? 20'h1c49a : QINDEX == 120 ? 20'h1409a : QINDEX == 112 ? 20'h1649a : 20'h2149a)};
        chroma_levels[155] = {20'h0b099, (QINDEX == 96 ? 20'h1c89b : QINDEX == 120 ? 20'h1449c : QINDEX == 112 ? 20'h1649a : 20'h2189b)};
        chroma_levels[156] = {20'h0b49d, (QINDEX == 96 ? 20'h1cc9c : QINDEX == 120 ? 20'h1449c : QINDEX == 112 ? 20'h1689c : 20'h21c9c)};
        chroma_levels[157] = {20'h0b49d, (QINDEX == 96 ? 20'h1d09e : QINDEX == 120 ? 20'h1489e : QINDEX == 112 ? 20'h1689c : 20'h2209d)};
        chroma_levels[158] = {20'h0b49d, (QINDEX == 96 ? 20'h1d09e : QINDEX == 120 ? 20'h1489e : QINDEX == 112 ? 20'h16c9e : 20'h2249e)};
        chroma_levels[159] = {20'h0b49d, (QINDEX == 96 ? 20'h1d49f : QINDEX == 120 ? 20'h14ca0 : QINDEX == 112 ? 20'h170a0 : 20'h2249e)};
        chroma_levels[160] = {20'h0b8a0, (QINDEX == 96 ? 20'h1d8a0 : QINDEX == 120 ? 20'h14ca0 : QINDEX == 112 ? 20'h170a0 : 20'h228a0)};
        chroma_levels[161] = {20'h0b8a0, (QINDEX == 96 ? 20'h1d8a0 : QINDEX == 120 ? 20'h150a1 : QINDEX == 112 ? 20'h174a1 : 20'h22ca1)};
        chroma_levels[162] = {20'h0b8a0, (QINDEX == 96 ? 20'h1dca2 : QINDEX == 120 ? 20'h150a1 : QINDEX == 112 ? 20'h174a1 : 20'h230a2)};
        chroma_levels[163] = {20'h0bca4, (QINDEX == 96 ? 20'h1e0a3 : QINDEX == 120 ? 20'h154a3 : QINDEX == 112 ? 20'h178a3 : 20'h234a3)};
        chroma_levels[164] = {20'h0bca4, (QINDEX == 96 ? 20'h1e4a5 : QINDEX == 120 ? 20'h154a3 : QINDEX == 112 ? 20'h17ca5 : 20'h238a4)};
        chroma_levels[165] = {20'h0bca4, (QINDEX == 96 ? 20'h1e4a5 : QINDEX == 120 ? 20'h158a5 : QINDEX == 112 ? 20'h17ca5 : 20'h23ca5)};
        chroma_levels[166] = {20'h0bca4, (QINDEX == 96 ? 20'h1e8a6 : QINDEX == 120 ? 20'h158a5 : QINDEX == 112 ? 20'h180a6 : 20'h23ca5)};
        chroma_levels[167] = {20'h0c0a7, (QINDEX == 96 ? 20'h1eca7 : QINDEX == 120 ? 20'h15ca7 : QINDEX == 112 ? 20'h180a6 : 20'h240a6)};
        chroma_levels[168] = {20'h0c0a7, (QINDEX == 96 ? 20'h1f0a9 : QINDEX == 120 ? 20'h15ca7 : QINDEX == 112 ? 20'h184a8 : 20'h244a8)};
        chroma_levels[169] = {20'h0c0a7, (QINDEX == 96 ? 20'h1f0a9 : QINDEX == 120 ? 20'h160a9 : QINDEX == 112 ? 20'h184a8 : 20'h248a9)};
        chroma_levels[170] = {20'h0c4ab, (QINDEX == 96 ? 20'h1f4aa : QINDEX == 120 ? 20'h160a9 : QINDEX == 112 ? 20'h188aa : 20'h24caa)};
        chroma_levels[171] = {20'h0c4ab, (QINDEX == 96 ? 20'h1f8ab : QINDEX == 120 ? 20'h164ab : QINDEX == 112 ? 20'h18cac : 20'h250ab)};
        chroma_levels[172] = {20'h0c4ab, (QINDEX == 96 ? 20'h1f8ab : QINDEX == 120 ? 20'h164ab : QINDEX == 112 ? 20'h18cac : 20'h254ac)};
        chroma_levels[173] = {20'h0c8ae, (QINDEX == 96 ? 20'h1fcad : QINDEX == 120 ? 20'h168ad : QINDEX == 112 ? 20'h190ad : 20'h258ad)};
        chroma_levels[174] = {20'h0c8ae, (QINDEX == 96 ? 20'h200ae : QINDEX == 120 ? 20'h168ad : QINDEX == 112 ? 20'h190ad : 20'h258ad)};
        chroma_levels[175] = {20'h0c8ae, (QINDEX == 96 ? 20'h204af : QINDEX == 120 ? 20'h16caf : QINDEX == 112 ? 20'h194af : 20'h25caf)};
        chroma_levels[176] = {20'h0c8ae, (QINDEX == 96 ? 20'h204af : QINDEX == 120 ? 20'h16caf : QINDEX == 112 ? 20'h194af : 20'h260b0)};
        chroma_levels[177] = {20'h0ccb2, (QINDEX == 96 ? 20'h208b1 : QINDEX == 120 ? 20'h170b1 : QINDEX == 112 ? 20'h198b1 : 20'h264b1)};
        chroma_levels[178] = {20'h0ccb2, (QINDEX == 96 ? 20'h20cb2 : QINDEX == 120 ? 20'h170b1 : QINDEX == 112 ? 20'h19cb3 : 20'h268b2)};
        chroma_levels[179] = {20'h0ccb2, (QINDEX == 96 ? 20'h210b3 : QINDEX == 120 ? 20'h174b3 : QINDEX == 112 ? 20'h19cb3 : 20'h26cb3)};
        chroma_levels[180] = {20'h0d0b5, (QINDEX == 96 ? 20'h210b3 : QINDEX == 120 ? 20'h178b5 : QINDEX == 112 ? 20'h1a0b4 : 20'h270b4)};
        chroma_levels[181] = {20'h0d0b5, (QINDEX == 96 ? 20'h214b5 : QINDEX == 120 ? 20'h178b5 : QINDEX == 112 ? 20'h1a0b4 : 20'h270b4)};
        chroma_levels[182] = {20'h0d0b5, (QINDEX == 96 ? 20'h218b6 : QINDEX == 120 ? 20'h17cb7 : QINDEX == 112 ? 20'h1a4b6 : 20'h274b6)};
        chroma_levels[183] = {20'h0d0b5, (QINDEX == 96 ? 20'h21cb8 : QINDEX == 120 ? 20'h17cb7 : QINDEX == 112 ? 20'h1a4b6 : 20'h278b7)};
        chroma_levels[184] = {20'h0d4b9, (QINDEX == 96 ? 20'h21cb8 : QINDEX == 120 ? 20'h180b9 : QINDEX == 112 ? 20'h1a8b8 : 20'h27cb8)};
        chroma_levels[185] = {20'h0d4b9, (QINDEX == 96 ? 20'h220b9 : QINDEX == 120 ? 20'h180b9 : QINDEX == 112 ? 20'h1acba : 20'h280b9)};
        chroma_levels[186] = {20'h0d4b9, (QINDEX == 96 ? 20'h224ba : QINDEX == 120 ? 20'h184ba : QINDEX == 112 ? 20'h1acba : 20'h284ba)};
        chroma_levels[187] = {20'h0d8bc, (QINDEX == 96 ? 20'h228bc : QINDEX == 120 ? 20'h184ba : QINDEX == 112 ? 20'h1b0bb : 20'h288bb)};
        chroma_levels[188] = {20'h0d8bc, (QINDEX == 96 ? 20'h228bc : QINDEX == 120 ? 20'h188bc : QINDEX == 112 ? 20'h1b0bb : 20'h288bb)};
        chroma_levels[189] = {20'h0d8bc, (QINDEX == 96 ? 20'h22cbd : QINDEX == 120 ? 20'h188bc : QINDEX == 112 ? 20'h1b4bd : 20'h28cbc)};
        chroma_levels[190] = {20'h0d8bc, (QINDEX == 96 ? 20'h230be : QINDEX == 120 ? 20'h18cbe : QINDEX == 112 ? 20'h1b4bd : 20'h290be)};
        chroma_levels[191] = {20'h0dcc0, (QINDEX == 96 ? 20'h230be : QINDEX == 120 ? 20'h18cbe : QINDEX == 112 ? 20'h1b8bf : 20'h294bf)};
        chroma_levels[192] = {20'h0dcc0, (QINDEX == 96 ? 20'h234c0 : QINDEX == 120 ? 20'h190c0 : QINDEX == 112 ? 20'h1bcc1 : 20'h298c0)};
        chroma_levels[193] = {20'h0dcc0, (QINDEX == 96 ? 20'h238c1 : QINDEX == 120 ? 20'h190c0 : QINDEX == 112 ? 20'h1bcc1 : 20'h29cc1)};
        chroma_levels[194] = {20'h0e0c3, (QINDEX == 96 ? 20'h23cc2 : QINDEX == 120 ? 20'h194c2 : QINDEX == 112 ? 20'h1c0c2 : 20'h2a0c2)};
        chroma_levels[195] = {20'h0e0c3, (QINDEX == 96 ? 20'h23cc2 : QINDEX == 120 ? 20'h194c2 : QINDEX == 112 ? 20'h1c0c2 : 20'h2a4c3)};
        chroma_levels[196] = {20'h0e0c3, (QINDEX == 96 ? 20'h240c4 : QINDEX == 120 ? 20'h198c4 : QINDEX == 112 ? 20'h1c4c4 : 20'h2a4c3)};
        chroma_levels[197] = {20'h0e0c3, (QINDEX == 96 ? 20'h244c5 : QINDEX == 120 ? 20'h198c4 : QINDEX == 112 ? 20'h1c8c6 : 20'h2a8c5)};
        chroma_levels[198] = {20'h0e4c7, (QINDEX == 96 ? 20'h248c6 : QINDEX == 120 ? 20'h19cc6 : QINDEX == 112 ? 20'h1c8c6 : 20'h2acc6)};
        chroma_levels[199] = {20'h0e4c7, (QINDEX == 96 ? 20'h248c6 : QINDEX == 120 ? 20'h19cc6 : QINDEX == 112 ? 20'h1ccc7 : 20'h2b0c7)};
        chroma_levels[200] = {20'h0e4c7, (QINDEX == 96 ? 20'h24cc8 : QINDEX == 120 ? 20'h1a0c8 : QINDEX == 112 ? 20'h1ccc7 : 20'h2b4c8)};
        chroma_levels[201] = {20'h0e8ca, (QINDEX == 96 ? 20'h250c9 : QINDEX == 120 ? 20'h1a0c8 : QINDEX == 112 ? 20'h1d0c9 : 20'h2b8c9)};
        chroma_levels[202] = {20'h0e8ca, (QINDEX == 96 ? 20'h254cb : QINDEX == 120 ? 20'h1a4ca : QINDEX == 112 ? 20'h1d0c9 : 20'h2bcca)};
        chroma_levels[203] = {20'h0e8ca, (QINDEX == 96 ? 20'h254cb : QINDEX == 120 ? 20'h1a4ca : QINDEX == 112 ? 20'h1d4cb : 20'h2bcca)};
        chroma_levels[204] = {20'h0e8ca, (QINDEX == 96 ? 20'h258cc : QINDEX == 120 ? 20'h1a8cc : QINDEX == 112 ? 20'h1d8cd : 20'h2c0cb)};
        chroma_levels[205] = {20'h0ecce, (QINDEX == 96 ? 20'h25ccd : QINDEX == 120 ? 20'h1acce : QINDEX == 112 ? 20'h1d8cd : 20'h2c4cd)};
        chroma_levels[206] = {20'h0ecce, (QINDEX == 96 ? 20'h260cf : QINDEX == 120 ? 20'h1acce : QINDEX == 112 ? 20'h1dcce : 20'h2c8ce)};
        chroma_levels[207] = {20'h0ecce, (QINDEX == 96 ? 20'h260cf : QINDEX == 120 ? 20'h1b0d0 : QINDEX == 112 ? 20'h1dcce : 20'h2cccf)};
        chroma_levels[208] = {20'h0f0d1, (QINDEX == 96 ? 20'h264d0 : QINDEX == 120 ? 20'h1b0d0 : QINDEX == 112 ? 20'h1e0d0 : 20'h2d0d0)};
        chroma_levels[209] = {20'h0f0d1, (QINDEX == 96 ? 20'h268d1 : QINDEX == 120 ? 20'h1b4d1 : QINDEX == 112 ? 20'h1e0d0 : 20'h2d4d1)};
        chroma_levels[210] = {20'h0f0d1, (QINDEX == 96 ? 20'h268d1 : QINDEX == 120 ? 20'h1b4d1 : QINDEX == 112 ? 20'h1e4d2 : 20'h2d8d2)};
        chroma_levels[211] = {20'h0f0d1, (QINDEX == 96 ? 20'h26cd3 : QINDEX == 120 ? 20'h1b8d3 : QINDEX == 112 ? 20'h1e8d4 : 20'h2d8d2)};
        chroma_levels[212] = {20'h0f4d5, (QINDEX == 96 ? 20'h270d4 : QINDEX == 120 ? 20'h1b8d3 : QINDEX == 112 ? 20'h1e8d4 : 20'h2dcd4)};
        chroma_levels[213] = {20'h0f4d5, (QINDEX == 96 ? 20'h274d5 : QINDEX == 120 ? 20'h1bcd5 : QINDEX == 112 ? 20'h1ecd5 : 20'h2e0d5)};
        chroma_levels[214] = {20'h0f4d5, (QINDEX == 96 ? 20'h274d5 : QINDEX == 120 ? 20'h1bcd5 : QINDEX == 112 ? 20'h1ecd5 : 20'h2e4d6)};
        chroma_levels[215] = {20'h0f8d8, (QINDEX == 96 ? 20'h278d7 : QINDEX == 120 ? 20'h1c0d7 : QINDEX == 112 ? 20'h1f0d7 : 20'h2e8d7)};
        chroma_levels[216] = {20'h0f8d8, (QINDEX == 96 ? 20'h27cd8 : QINDEX == 120 ? 20'h1c0d7 : QINDEX == 112 ? 20'h1f0d7 : 20'h2ecd8)};
        chroma_levels[217] = {20'h0f8d8, (QINDEX == 96 ? 20'h280d9 : QINDEX == 120 ? 20'h1c4d9 : QINDEX == 112 ? 20'h1f4d9 : 20'h2f0d9)};
        chroma_levels[218] = {20'h0f8d8, (QINDEX == 96 ? 20'h280d9 : QINDEX == 120 ? 20'h1c4d9 : QINDEX == 112 ? 20'h1f8db : 20'h2f0d9)};
        chroma_levels[219] = {20'h0fcdc, (QINDEX == 96 ? 20'h284db : QINDEX == 120 ? 20'h1c8db : QINDEX == 112 ? 20'h1f8db : 20'h2f4db)};
        chroma_levels[220] = {20'h0fcdc, (QINDEX == 96 ? 20'h288dc : QINDEX == 120 ? 20'h1c8db : QINDEX == 112 ? 20'h1fcdc : 20'h2f8dc)};
        chroma_levels[221] = {20'h0fcdc, (QINDEX == 96 ? 20'h28cde : QINDEX == 120 ? 20'h1ccdd : QINDEX == 112 ? 20'h1fcdc : 20'h2fcdd)};
        chroma_levels[222] = {20'h100df, (QINDEX == 96 ? 20'h28cde : QINDEX == 120 ? 20'h1ccdd : QINDEX == 112 ? 20'h200de : 20'h300de)};
        chroma_levels[223] = {20'h100df, (QINDEX == 96 ? 20'h290df : QINDEX == 120 ? 20'h1d0df : QINDEX == 112 ? 20'h200de : 20'h304df)};
        chroma_levels[224] = {20'h100df, (QINDEX == 96 ? 20'h294e0 : QINDEX == 120 ? 20'h1d0df : QINDEX == 112 ? 20'h204e0 : 20'h308e0)};
        chroma_levels[225] = {20'h100df, (QINDEX == 96 ? 20'h294e0 : QINDEX == 120 ? 20'h1d4e1 : QINDEX == 112 ? 20'h208e1 : 20'h308e0)};
        chroma_levels[226] = {20'h104e2, (QINDEX == 96 ? 20'h298e2 : QINDEX == 120 ? 20'h1d4e1 : QINDEX == 112 ? 20'h208e1 : 20'h30ce1)};
        chroma_levels[227] = {20'h104e2, (QINDEX == 96 ? 20'h29ce3 : QINDEX == 120 ? 20'h1d8e3 : QINDEX == 112 ? 20'h20ce3 : 20'h310e3)};
        chroma_levels[228] = {20'h104e2, (QINDEX == 96 ? 20'h2a0e4 : QINDEX == 120 ? 20'h1d8e3 : QINDEX == 112 ? 20'h20ce3 : 20'h314e4)};
        chroma_levels[229] = {20'h108e6, (QINDEX == 96 ? 20'h2a0e4 : QINDEX == 120 ? 20'h1dce5 : QINDEX == 112 ? 20'h210e5 : 20'h318e5)};
        chroma_levels[230] = {20'h108e6, (QINDEX == 96 ? 20'h2a4e6 : QINDEX == 120 ? 20'h1e0e7 : QINDEX == 112 ? 20'h214e7 : 20'h31ce6)};
        chroma_levels[231] = {20'h108e6, (QINDEX == 96 ? 20'h2a8e7 : QINDEX == 120 ? 20'h1e0e7 : QINDEX == 112 ? 20'h214e7 : 20'h320e7)};
        chroma_levels[232] = {20'h108e6, (QINDEX == 96 ? 20'h2ace8 : QINDEX == 120 ? 20'h1e4e9 : QINDEX == 112 ? 20'h218e8 : 20'h324e8)};
        chroma_levels[233] = {20'h10ce9, (QINDEX == 96 ? 20'h2ace8 : QINDEX == 120 ? 20'h1e4e9 : QINDEX == 112 ? 20'h218e8 : 20'h324e8)};
        chroma_levels[234] = {20'h10ce9, (QINDEX == 96 ? 20'h2b0ea : QINDEX == 120 ? 20'h1e8ea : QINDEX == 112 ? 20'h21cea : 20'h328ea)};
        chroma_levels[235] = {20'h10ce9, (QINDEX == 96 ? 20'h2b4eb : QINDEX == 120 ? 20'h1e8ea : QINDEX == 112 ? 20'h21cea : 20'h32ceb)};
        chroma_levels[236] = {20'h110ed, (QINDEX == 96 ? 20'h2b8ed : QINDEX == 120 ? 20'h1ecec : QINDEX == 112 ? 20'h220ec : 20'h330ec)};
        chroma_levels[237] = {20'h110ed, (QINDEX == 96 ? 20'h2b8ed : QINDEX == 120 ? 20'h1ecec : QINDEX == 112 ? 20'h224ee : 20'h334ed)};
        chroma_levels[238] = {20'h110ed, (QINDEX == 96 ? 20'h2bcee : QINDEX == 120 ? 20'h1f0ee : QINDEX == 112 ? 20'h224ee : 20'h338ee)};
        chroma_levels[239] = {20'h110ed, (QINDEX == 96 ? 20'h2c0ef : QINDEX == 120 ? 20'h1f0ee : QINDEX == 112 ? 20'h228ef : 20'h33cef)};
        chroma_levels[240] = {20'h114f0, (QINDEX == 96 ? 20'h2c4f1 : QINDEX == 120 ? 20'h1f4f0 : QINDEX == 112 ? 20'h228ef : 20'h33cef)};
        chroma_levels[241] = {20'h114f0, (QINDEX == 96 ? 20'h2c4f1 : QINDEX == 120 ? 20'h1f4f0 : QINDEX == 112 ? 20'h22cf1 : 20'h340f1)};
        chroma_levels[242] = {20'h114f0, (QINDEX == 96 ? 20'h2c8f2 : QINDEX == 120 ? 20'h1f8f2 : QINDEX == 112 ? 20'h22cf1 : 20'h344f2)};
        chroma_levels[243] = {20'h118f4, (QINDEX == 96 ? 20'h2ccf3 : QINDEX == 120 ? 20'h1f8f2 : QINDEX == 112 ? 20'h230f3 : 20'h348f3)};
        chroma_levels[244] = {20'h118f4, (QINDEX == 96 ? 20'h2ccf3 : QINDEX == 120 ? 20'h1fcf4 : QINDEX == 112 ? 20'h234f5 : 20'h34cf4)};
        chroma_levels[245] = {20'h118f4, (QINDEX == 96 ? 20'h2d0f5 : QINDEX == 120 ? 20'h1fcf4 : QINDEX == 112 ? 20'h234f5 : 20'h350f5)};
        chroma_levels[246] = {20'h118f4, (QINDEX == 96 ? 20'h2d4f6 : QINDEX == 120 ? 20'h200f6 : QINDEX == 112 ? 20'h238f6 : 20'h354f6)};
        chroma_levels[247] = {20'h11cf7, (QINDEX == 96 ? 20'h2d8f7 : QINDEX == 120 ? 20'h200f6 : QINDEX == 112 ? 20'h238f6 : 20'h358f7)};
        chroma_levels[248] = {20'h11cf7, (QINDEX == 96 ? 20'h2d8f7 : QINDEX == 120 ? 20'h204f8 : QINDEX == 112 ? 20'h23cf8 : 20'h358f7)};
        chroma_levels[249] = {20'h11cf7, (QINDEX == 96 ? 20'h2dcf9 : QINDEX == 120 ? 20'h204f8 : QINDEX == 112 ? 20'h240fa : 20'h35cf9)};
        chroma_levels[250] = {20'h120fb, (QINDEX == 96 ? 20'h2e0fa : QINDEX == 120 ? 20'h208fa : QINDEX == 112 ? 20'h240fa : 20'h360fa)};
        chroma_levels[251] = {20'h120fb, (QINDEX == 96 ? 20'h2e4fb : QINDEX == 120 ? 20'h208fa : QINDEX == 112 ? 20'h244fb : 20'h364fb)};
        chroma_levels[252] = {20'h120fb, (QINDEX == 96 ? 20'h2e4fb : QINDEX == 120 ? 20'h20cfc : QINDEX == 112 ? 20'h244fb : 20'h368fc)};
        chroma_levels[253] = {20'h120fb, (QINDEX == 96 ? 20'h2e8fd : QINDEX == 120 ? 20'h20cfc : QINDEX == 112 ? 20'h248fd : 20'h36cfd)};
        chroma_levels[254] = {20'h124fe, (QINDEX == 96 ? 20'h2ecfe : QINDEX == 120 ? 20'h210fe : QINDEX == 112 ? 20'h248fd : 20'h370fe)};
        chroma_levels[255] = {20'h124fe, (QINDEX == 96 ? 20'h2f100 : QINDEX == 120 ? 20'h210fe : QINDEX == 112 ? 20'h24cff : 20'h370fe)};
        chroma_levels[256] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
        chroma_levels[257] = {20'hedf02, (QINDEX == 96 ? 20'hd1301 : QINDEX == 120 ? 20'hdf302 : QINDEX == 112 ? 20'hdb701 : 20'hc9302)};
        chroma_levels[258] = {20'hedf02, (QINDEX == 96 ? 20'hd1702 : QINDEX == 120 ? 20'hdf302 : QINDEX == 112 ? 20'hdbb03 : 20'hc9302)};
        chroma_levels[259] = {20'hee305, (QINDEX == 96 ? 20'hd1b03 : QINDEX == 120 ? 20'hdf704 : QINDEX == 112 ? 20'hdbb03 : 20'hc9703)};
        chroma_levels[260] = {20'hee305, (QINDEX == 96 ? 20'hd1f05 : QINDEX == 120 ? 20'hdf704 : QINDEX == 112 ? 20'hdbf05 : 20'hc9b04)};
        chroma_levels[261] = {20'hee305, (QINDEX == 96 ? 20'hd1f05 : QINDEX == 120 ? 20'hdfb06 : QINDEX == 112 ? 20'hdbf05 : 20'hc9f05)};
        chroma_levels[262] = {20'hee305, (QINDEX == 96 ? 20'hd2306 : QINDEX == 120 ? 20'hdfb06 : QINDEX == 112 ? 20'hdc306 : 20'hca306)};
        chroma_levels[263] = {20'hee709, (QINDEX == 96 ? 20'hd2707 : QINDEX == 120 ? 20'hdff08 : QINDEX == 112 ? 20'hdc708 : 20'hca708)};
        chroma_levels[264] = {20'hee709, (QINDEX == 96 ? 20'hd2b09 : QINDEX == 120 ? 20'hdff08 : QINDEX == 112 ? 20'hdc708 : 20'hcab09)};
        chroma_levels[265] = {20'hee709, (QINDEX == 96 ? 20'hd2b09 : QINDEX == 120 ? 20'he030a : QINDEX == 112 ? 20'hdcb0a : 20'hcaf0a)};
        chroma_levels[266] = {20'heeb0c, (QINDEX == 96 ? 20'hd2f0a : QINDEX == 120 ? 20'he030a : QINDEX == 112 ? 20'hdcb0a : 20'hcaf0a)};
        chroma_levels[267] = {20'heeb0c, (QINDEX == 96 ? 20'hd330b : QINDEX == 120 ? 20'he070c : QINDEX == 112 ? 20'hdcf0c : 20'hcb30b)};
        chroma_levels[268] = {20'heeb0c, (QINDEX == 96 ? 20'hd370d : QINDEX == 120 ? 20'he070c : QINDEX == 112 ? 20'hdcf0c : 20'hcb70c)};
        chroma_levels[269] = {20'heeb0c, (QINDEX == 96 ? 20'hd370d : QINDEX == 120 ? 20'he0b0e : QINDEX == 112 ? 20'hdd30d : 20'hcbb0d)};
        chroma_levels[270] = {20'heef10, (QINDEX == 96 ? 20'hd3b0e : QINDEX == 120 ? 20'he0b0e : QINDEX == 112 ? 20'hdd70f : 20'hcbf0e)};
        chroma_levels[271] = {20'heef10, (QINDEX == 96 ? 20'hd3f0f : QINDEX == 120 ? 20'he0f10 : QINDEX == 112 ? 20'hdd70f : 20'hcc310)};
        chroma_levels[272] = {20'heef10, (QINDEX == 96 ? 20'hd4311 : QINDEX == 120 ? 20'he0f10 : QINDEX == 112 ? 20'hddb11 : 20'hcc711)};
        chroma_levels[273] = {20'hef313, (QINDEX == 96 ? 20'hd4311 : QINDEX == 120 ? 20'he1312 : QINDEX == 112 ? 20'hddb11 : 20'hcc711)};
        chroma_levels[274] = {20'hef313, (QINDEX == 96 ? 20'hd4712 : QINDEX == 120 ? 20'he1312 : QINDEX == 112 ? 20'hddf12 : 20'hccb12)};
        chroma_levels[275] = {20'hef313, (QINDEX == 96 ? 20'hd4b14 : QINDEX == 120 ? 20'he1714 : QINDEX == 112 ? 20'hddf12 : 20'hccf13)};
        chroma_levels[276] = {20'hef313, (QINDEX == 96 ? 20'hd4b14 : QINDEX == 120 ? 20'he1714 : QINDEX == 112 ? 20'hde314 : 20'hcd314)};
        chroma_levels[277] = {20'hef717, (QINDEX == 96 ? 20'hd4f15 : QINDEX == 120 ? 20'he1b16 : QINDEX == 112 ? 20'hde716 : 20'hcd715)};
        chroma_levels[278] = {20'hef717, (QINDEX == 96 ? 20'hd5316 : QINDEX == 120 ? 20'he1b16 : QINDEX == 112 ? 20'hde716 : 20'hcdb17)};
        chroma_levels[279] = {20'hef717, (QINDEX == 96 ? 20'hd5718 : QINDEX == 120 ? 20'he1f18 : QINDEX == 112 ? 20'hdeb18 : 20'hcdf18)};
        chroma_levels[280] = {20'hefb1a, (QINDEX == 96 ? 20'hd5718 : QINDEX == 120 ? 20'he1f18 : QINDEX == 112 ? 20'hdeb18 : 20'hcdf18)};
        chroma_levels[281] = {20'hefb1a, (QINDEX == 96 ? 20'hd5b19 : QINDEX == 120 ? 20'he2319 : QINDEX == 112 ? 20'hdef19 : 20'hce319)};
        chroma_levels[282] = {20'hefb1a, (QINDEX == 96 ? 20'hd5f1a : QINDEX == 120 ? 20'he271b : QINDEX == 112 ? 20'hdef19 : 20'hce71a)};
        chroma_levels[283] = {20'hefb1a, (QINDEX == 96 ? 20'hd631c : QINDEX == 120 ? 20'he271b : QINDEX == 112 ? 20'hdf31b : 20'hceb1b)};
        chroma_levels[284] = {20'heff1e, (QINDEX == 96 ? 20'hd631c : QINDEX == 120 ? 20'he2b1d : QINDEX == 112 ? 20'hdf71d : 20'hcef1c)};
        chroma_levels[285] = {20'heff1e, (QINDEX == 96 ? 20'hd671d : QINDEX == 120 ? 20'he2b1d : QINDEX == 112 ? 20'hdf71d : 20'hcf31d)};
        chroma_levels[286] = {20'heff1e, (QINDEX == 96 ? 20'hd6b1e : QINDEX == 120 ? 20'he2f1f : QINDEX == 112 ? 20'hdfb1f : 20'hcf71f)};
        chroma_levels[287] = {20'hf0321, (QINDEX == 96 ? 20'hd6f20 : QINDEX == 120 ? 20'he2f1f : QINDEX == 112 ? 20'hdfb1f : 20'hcfb20)};
        chroma_levels[288] = {20'hf0321, (QINDEX == 96 ? 20'hd6f20 : QINDEX == 120 ? 20'he3321 : QINDEX == 112 ? 20'hdff20 : 20'hcfb20)};
        chroma_levels[289] = {20'hf0321, (QINDEX == 96 ? 20'hd7321 : QINDEX == 120 ? 20'he3321 : QINDEX == 112 ? 20'he0322 : 20'hcff21)};
        chroma_levels[290] = {20'hf0321, (QINDEX == 96 ? 20'hd7723 : QINDEX == 120 ? 20'he3723 : QINDEX == 112 ? 20'he0322 : 20'hd0322)};
        chroma_levels[291] = {20'hf0725, (QINDEX == 96 ? 20'hd7b24 : QINDEX == 120 ? 20'he3723 : QINDEX == 112 ? 20'he0724 : 20'hd0723)};
        chroma_levels[292] = {20'hf0725, (QINDEX == 96 ? 20'hd7b24 : QINDEX == 120 ? 20'he3b25 : QINDEX == 112 ? 20'he0724 : 20'hd0b24)};
        chroma_levels[293] = {20'hf0725, (QINDEX == 96 ? 20'hd7f25 : QINDEX == 120 ? 20'he3b25 : QINDEX == 112 ? 20'he0b26 : 20'hd0f26)};
        chroma_levels[294] = {20'hf0b28, (QINDEX == 96 ? 20'hd8327 : QINDEX == 120 ? 20'he3f27 : QINDEX == 112 ? 20'he0b26 : 20'hd1327)};
        chroma_levels[295] = {20'hf0b28, (QINDEX == 96 ? 20'hd8327 : QINDEX == 120 ? 20'he3f27 : QINDEX == 112 ? 20'he0f27 : 20'hd1327)};
        chroma_levels[296] = {20'hf0b28, (QINDEX == 96 ? 20'hd8728 : QINDEX == 120 ? 20'he4329 : QINDEX == 112 ? 20'he1329 : 20'hd1728)};
        chroma_levels[297] = {20'hf0b28, (QINDEX == 96 ? 20'hd8b29 : QINDEX == 120 ? 20'he4329 : QINDEX == 112 ? 20'he1329 : 20'hd1b29)};
        chroma_levels[298] = {20'hf0f2c, (QINDEX == 96 ? 20'hd8f2b : QINDEX == 120 ? 20'he472b : QINDEX == 112 ? 20'he172b : 20'hd1f2a)};
        chroma_levels[299] = {20'hf0f2c, (QINDEX == 96 ? 20'hd8f2b : QINDEX == 120 ? 20'he472b : QINDEX == 112 ? 20'he172b : 20'hd232b)};
        chroma_levels[300] = {20'hf0f2c, (QINDEX == 96 ? 20'hd932c : QINDEX == 120 ? 20'he4b2d : QINDEX == 112 ? 20'he1b2c : 20'hd272c)};
        chroma_levels[301] = {20'hf132f, (QINDEX == 96 ? 20'hd972d : QINDEX == 120 ? 20'he4b2d : QINDEX == 112 ? 20'he1b2c : 20'hd2b2e)};
        chroma_levels[302] = {20'hf132f, (QINDEX == 96 ? 20'hd9b2f : QINDEX == 120 ? 20'he4f2f : QINDEX == 112 ? 20'he1f2e : 20'hd2b2e)};
        chroma_levels[303] = {20'hf132f, (QINDEX == 96 ? 20'hd9b2f : QINDEX == 120 ? 20'he4f2f : QINDEX == 112 ? 20'he2330 : 20'hd2f2f)};
        chroma_levels[304] = {20'hf132f, (QINDEX == 96 ? 20'hd9f30 : QINDEX == 120 ? 20'he5331 : QINDEX == 112 ? 20'he2330 : 20'hd3330)};
        chroma_levels[305] = {20'hf1733, (QINDEX == 96 ? 20'hda331 : QINDEX == 120 ? 20'he5331 : QINDEX == 112 ? 20'he2732 : 20'hd3731)};
        chroma_levels[306] = {20'hf1733, (QINDEX == 96 ? 20'hda331 : QINDEX == 120 ? 20'he5732 : QINDEX == 112 ? 20'he2732 : 20'hd3b32)};
        chroma_levels[307] = {20'hf1733, (QINDEX == 96 ? 20'hda733 : QINDEX == 120 ? 20'he5b34 : QINDEX == 112 ? 20'he2b33 : 20'hd3f33)};
        chroma_levels[308] = {20'hf1b36, (QINDEX == 96 ? 20'hdab34 : QINDEX == 120 ? 20'he5b34 : QINDEX == 112 ? 20'he2b33 : 20'hd4335)};
        chroma_levels[309] = {20'hf1b36, (QINDEX == 96 ? 20'hdaf36 : QINDEX == 120 ? 20'he5f36 : QINDEX == 112 ? 20'he2f35 : 20'hd4736)};
        chroma_levels[310] = {20'hf1b36, (QINDEX == 96 ? 20'hdaf36 : QINDEX == 120 ? 20'he5f36 : QINDEX == 112 ? 20'he3337 : 20'hd4736)};
        chroma_levels[311] = {20'hf1b36, (QINDEX == 96 ? 20'hdb337 : QINDEX == 120 ? 20'he6338 : QINDEX == 112 ? 20'he3337 : 20'hd4b37)};
        chroma_levels[312] = {20'hf1f39, (QINDEX == 96 ? 20'hdb738 : QINDEX == 120 ? 20'he6338 : QINDEX == 112 ? 20'he3739 : 20'hd4f38)};
        chroma_levels[313] = {20'hf1f39, (QINDEX == 96 ? 20'hdbb3a : QINDEX == 120 ? 20'he673a : QINDEX == 112 ? 20'he3739 : 20'hd5339)};
        chroma_levels[314] = {20'hf1f39, (QINDEX == 96 ? 20'hdbb3a : QINDEX == 120 ? 20'he673a : QINDEX == 112 ? 20'he3b3a : 20'hd573a)};
        chroma_levels[315] = {20'hf233d, (QINDEX == 96 ? 20'hdbf3b : QINDEX == 120 ? 20'he6b3c : QINDEX == 112 ? 20'he3b3a : 20'hd5b3c)};
        chroma_levels[316] = {20'hf233d, (QINDEX == 96 ? 20'hdc33c : QINDEX == 120 ? 20'he6b3c : QINDEX == 112 ? 20'he3f3c : 20'hd5f3d)};
        chroma_levels[317] = {20'hf233d, (QINDEX == 96 ? 20'hdc73e : QINDEX == 120 ? 20'he6f3e : QINDEX == 112 ? 20'he433e : 20'hd5f3d)};
        chroma_levels[318] = {20'hf233d, (QINDEX == 96 ? 20'hdc73e : QINDEX == 120 ? 20'he6f3e : QINDEX == 112 ? 20'he433e : 20'hd633e)};
        chroma_levels[319] = {20'hf2740, (QINDEX == 96 ? 20'hdcb3f : QINDEX == 120 ? 20'he7340 : QINDEX == 112 ? 20'he4740 : 20'hd673f)};
        chroma_levels[320] = {20'hf2740, (QINDEX == 96 ? 20'hdcf40 : QINDEX == 120 ? 20'he7340 : QINDEX == 112 ? 20'he4740 : 20'hd6b40)};
        chroma_levels[321] = {20'hf2740, (QINDEX == 96 ? 20'hdd342 : QINDEX == 120 ? 20'he7742 : QINDEX == 112 ? 20'he4b41 : 20'hd6f41)};
        chroma_levels[322] = {20'hf2b44, (QINDEX == 96 ? 20'hdd342 : QINDEX == 120 ? 20'he7742 : QINDEX == 112 ? 20'he4f43 : 20'hd7342)};
        chroma_levels[323] = {20'hf2b44, (QINDEX == 96 ? 20'hdd743 : QINDEX == 120 ? 20'he7b44 : QINDEX == 112 ? 20'he4f43 : 20'hd7744)};
        chroma_levels[324] = {20'hf2b44, (QINDEX == 96 ? 20'hddb44 : QINDEX == 120 ? 20'he7b44 : QINDEX == 112 ? 20'he5345 : 20'hd7b45)};
        chroma_levels[325] = {20'hf2b44, (QINDEX == 96 ? 20'hddb44 : QINDEX == 120 ? 20'he7f46 : QINDEX == 112 ? 20'he5345 : 20'hd7b45)};
        chroma_levels[326] = {20'hf2f47, (QINDEX == 96 ? 20'hddf46 : QINDEX == 120 ? 20'he7f46 : QINDEX == 112 ? 20'he5747 : 20'hd7f46)};
        chroma_levels[327] = {20'hf2f47, (QINDEX == 96 ? 20'hde347 : QINDEX == 120 ? 20'he8348 : QINDEX == 112 ? 20'he5747 : 20'hd8347)};
        chroma_levels[328] = {20'hf2f47, (QINDEX == 96 ? 20'hde749 : QINDEX == 120 ? 20'he8348 : QINDEX == 112 ? 20'he5b48 : 20'hd8748)};
        chroma_levels[329] = {20'hf334b, (QINDEX == 96 ? 20'hde749 : QINDEX == 120 ? 20'he8749 : QINDEX == 112 ? 20'he5f4a : 20'hd8b49)};
        chroma_levels[330] = {20'hf334b, (QINDEX == 96 ? 20'hdeb4a : QINDEX == 120 ? 20'he8749 : QINDEX == 112 ? 20'he5f4a : 20'hd8f4b)};
        chroma_levels[331] = {20'hf334b, (QINDEX == 96 ? 20'hdef4b : QINDEX == 120 ? 20'he8b4b : QINDEX == 112 ? 20'he634c : 20'hd934c)};
        chroma_levels[332] = {20'hf374e, (QINDEX == 96 ? 20'hdf34d : QINDEX == 120 ? 20'he8f4d : QINDEX == 112 ? 20'he634c : 20'hd934c)};
        chroma_levels[333] = {20'hf374e, (QINDEX == 96 ? 20'hdf34d : QINDEX == 120 ? 20'he8f4d : QINDEX == 112 ? 20'he674d : 20'hd974d)};
        chroma_levels[334] = {20'hf374e, (QINDEX == 96 ? 20'hdf74e : QINDEX == 120 ? 20'he934f : QINDEX == 112 ? 20'he674d : 20'hd9b4e)};
        chroma_levels[335] = {20'hf374e, (QINDEX == 96 ? 20'hdfb4f : QINDEX == 120 ? 20'he934f : QINDEX == 112 ? 20'he6b4f : 20'hd9f4f)};
        chroma_levels[336] = {20'hf3b52, (QINDEX == 96 ? 20'hdff51 : QINDEX == 120 ? 20'he9751 : QINDEX == 112 ? 20'he6f51 : 20'hda350)};
        chroma_levels[337] = {20'hf3b52, (QINDEX == 96 ? 20'hdff51 : QINDEX == 120 ? 20'he9751 : QINDEX == 112 ? 20'he6f51 : 20'hda751)};
        chroma_levels[338] = {20'hf3b52, (QINDEX == 96 ? 20'he0352 : QINDEX == 120 ? 20'he9b53 : QINDEX == 112 ? 20'he7353 : 20'hdab53)};
        chroma_levels[339] = {20'hf3f55, (QINDEX == 96 ? 20'he0753 : QINDEX == 120 ? 20'he9b53 : QINDEX == 112 ? 20'he7353 : 20'hdab53)};
        chroma_levels[340] = {20'hf3f55, (QINDEX == 96 ? 20'he0b55 : QINDEX == 120 ? 20'he9f55 : QINDEX == 112 ? 20'he7754 : 20'hdaf54)};
        chroma_levels[341] = {20'hf3f55, (QINDEX == 96 ? 20'he0b55 : QINDEX == 120 ? 20'he9f55 : QINDEX == 112 ? 20'he7754 : 20'hdb355)};
        chroma_levels[342] = {20'hf3f55, (QINDEX == 96 ? 20'he0f56 : QINDEX == 120 ? 20'hea357 : QINDEX == 112 ? 20'he7b56 : 20'hdb756)};
        chroma_levels[343] = {20'hf4359, (QINDEX == 96 ? 20'he1358 : QINDEX == 120 ? 20'hea357 : QINDEX == 112 ? 20'he7f58 : 20'hdbb57)};
        chroma_levels[344] = {20'hf4359, (QINDEX == 96 ? 20'he1358 : QINDEX == 120 ? 20'hea759 : QINDEX == 112 ? 20'he7f58 : 20'hdbf58)};
        chroma_levels[345] = {20'hf4359, (QINDEX == 96 ? 20'he1759 : QINDEX == 120 ? 20'hea759 : QINDEX == 112 ? 20'he835a : 20'hdc35a)};
        chroma_levels[346] = {20'hf475c, (QINDEX == 96 ? 20'he1b5a : QINDEX == 120 ? 20'heab5b : QINDEX == 112 ? 20'he835a : 20'hdc75b)};
        chroma_levels[347] = {20'hf475c, (QINDEX == 96 ? 20'he1f5c : QINDEX == 120 ? 20'heab5b : QINDEX == 112 ? 20'he875b : 20'hdc75b)};
        chroma_levels[348] = {20'hf475c, (QINDEX == 96 ? 20'he1f5c : QINDEX == 120 ? 20'heaf5d : QINDEX == 112 ? 20'he8b5d : 20'hdcb5c)};
        chroma_levels[349] = {20'hf475c, (QINDEX == 96 ? 20'he235d : QINDEX == 120 ? 20'heaf5d : QINDEX == 112 ? 20'he8b5d : 20'hdcf5d)};
        chroma_levels[350] = {20'hf4b60, (QINDEX == 96 ? 20'he275e : QINDEX == 120 ? 20'heb35f : QINDEX == 112 ? 20'he8f5f : 20'hdd35e)};
        chroma_levels[351] = {20'hf4b60, (QINDEX == 96 ? 20'he2b60 : QINDEX == 120 ? 20'heb35f : QINDEX == 112 ? 20'he8f5f : 20'hdd75f)};
        chroma_levels[352] = {20'hf4b60, (QINDEX == 96 ? 20'he2b60 : QINDEX == 120 ? 20'heb761 : QINDEX == 112 ? 20'he9361 : 20'hddb61)};
        chroma_levels[353] = {20'hf4f63, (QINDEX == 96 ? 20'he2f61 : QINDEX == 120 ? 20'heb761 : QINDEX == 112 ? 20'he9361 : 20'hddf62)};
        chroma_levels[354] = {20'hf4f63, (QINDEX == 96 ? 20'he3362 : QINDEX == 120 ? 20'hebb62 : QINDEX == 112 ? 20'he9762 : 20'hddf62)};
        chroma_levels[355] = {20'hf4f63, (QINDEX == 96 ? 20'he3764 : QINDEX == 120 ? 20'hebb62 : QINDEX == 112 ? 20'he9b64 : 20'hde363)};
        chroma_levels[356] = {20'hf4f63, (QINDEX == 96 ? 20'he3764 : QINDEX == 120 ? 20'hebf64 : QINDEX == 112 ? 20'he9b64 : 20'hde764)};
        chroma_levels[357] = {20'hf5367, (QINDEX == 96 ? 20'he3b65 : QINDEX == 120 ? 20'hec366 : QINDEX == 112 ? 20'he9f66 : 20'hdeb65)};
        chroma_levels[358] = {20'hf5367, (QINDEX == 96 ? 20'he3f66 : QINDEX == 120 ? 20'hec366 : QINDEX == 112 ? 20'he9f66 : 20'hdef66)};
        chroma_levels[359] = {20'hf5367, (QINDEX == 96 ? 20'he3f66 : QINDEX == 120 ? 20'hec768 : QINDEX == 112 ? 20'hea367 : 20'hdf367)};
        chroma_levels[360] = {20'hf576a, (QINDEX == 96 ? 20'he4368 : QINDEX == 120 ? 20'hec768 : QINDEX == 112 ? 20'hea367 : 20'hdf769)};
        chroma_levels[361] = {20'hf576a, (QINDEX == 96 ? 20'he4769 : QINDEX == 120 ? 20'hecb6a : QINDEX == 112 ? 20'hea769 : 20'hdfb6a)};
        chroma_levels[362] = {20'hf576a, (QINDEX == 96 ? 20'he4b6b : QINDEX == 120 ? 20'hecb6a : QINDEX == 112 ? 20'heab6b : 20'hdfb6a)};
        chroma_levels[363] = {20'hf576a, (QINDEX == 96 ? 20'he4b6b : QINDEX == 120 ? 20'hecf6c : QINDEX == 112 ? 20'heab6b : 20'hdff6b)};
        chroma_levels[364] = {20'hf5b6e, (QINDEX == 96 ? 20'he4f6c : QINDEX == 120 ? 20'hecf6c : QINDEX == 112 ? 20'heaf6d : 20'he036c)};
        chroma_levels[365] = {20'hf5b6e, (QINDEX == 96 ? 20'he536d : QINDEX == 120 ? 20'hed36e : QINDEX == 112 ? 20'heaf6d : 20'he076d)};
        chroma_levels[366] = {20'hf5b6e, (QINDEX == 96 ? 20'he576f : QINDEX == 120 ? 20'hed36e : QINDEX == 112 ? 20'heb36e : 20'he0b6e)};
        chroma_levels[367] = {20'hf5f71, (QINDEX == 96 ? 20'he576f : QINDEX == 120 ? 20'hed770 : QINDEX == 112 ? 20'heb36e : 20'he0f70)};
        chroma_levels[368] = {20'hf5f71, (QINDEX == 96 ? 20'he5b70 : QINDEX == 120 ? 20'hed770 : QINDEX == 112 ? 20'heb770 : 20'he1371)};
        chroma_levels[369] = {20'hf5f71, (QINDEX == 96 ? 20'he5f71 : QINDEX == 120 ? 20'hedb72 : QINDEX == 112 ? 20'hebb72 : 20'he1371)};
        chroma_levels[370] = {20'hf5f71, (QINDEX == 96 ? 20'he6373 : QINDEX == 120 ? 20'hedb72 : QINDEX == 112 ? 20'hebb72 : 20'he1772)};
        chroma_levels[371] = {20'hf6375, (QINDEX == 96 ? 20'he6373 : QINDEX == 120 ? 20'hedf74 : QINDEX == 112 ? 20'hebf74 : 20'he1b73)};
        chroma_levels[372] = {20'hf6375, (QINDEX == 96 ? 20'he6774 : QINDEX == 120 ? 20'hedf74 : QINDEX == 112 ? 20'hebf74 : 20'he1f74)};
        chroma_levels[373] = {20'hf6375, (QINDEX == 96 ? 20'he6b75 : QINDEX == 120 ? 20'hee376 : QINDEX == 112 ? 20'hec375 : 20'he2375)};
        chroma_levels[374] = {20'hf6778, (QINDEX == 96 ? 20'he6f77 : QINDEX == 120 ? 20'hee376 : QINDEX == 112 ? 20'hec777 : 20'he2776)};
        chroma_levels[375] = {20'hf6778, (QINDEX == 96 ? 20'he6f77 : QINDEX == 120 ? 20'hee778 : QINDEX == 112 ? 20'hec777 : 20'he2b78)};
        chroma_levels[376] = {20'hf6778, (QINDEX == 96 ? 20'he7378 : QINDEX == 120 ? 20'hee778 : QINDEX == 112 ? 20'hecb79 : 20'he2b78)};
        chroma_levels[377] = {20'hf6778, (QINDEX == 96 ? 20'he7779 : QINDEX == 120 ? 20'heeb7a : QINDEX == 112 ? 20'hecb79 : 20'he2f79)};
        chroma_levels[378] = {20'hf6b7c, (QINDEX == 96 ? 20'he7779 : QINDEX == 120 ? 20'heeb7a : QINDEX == 112 ? 20'hecf7b : 20'he337a)};
        chroma_levels[379] = {20'hf6b7c, (QINDEX == 96 ? 20'he7b7b : QINDEX == 120 ? 20'heef7b : QINDEX == 112 ? 20'hecf7b : 20'he377b)};
        chroma_levels[380] = {20'hf6b7c, (QINDEX == 96 ? 20'he7f7c : QINDEX == 120 ? 20'heef7b : QINDEX == 112 ? 20'hed37c : 20'he3b7c)};
        chroma_levels[381] = {20'hf6f7f, (QINDEX == 96 ? 20'he837e : QINDEX == 120 ? 20'hef37d : QINDEX == 112 ? 20'hed77e : 20'he3f7d)};
        chroma_levels[382] = {20'hf6f7f, (QINDEX == 96 ? 20'he837e : QINDEX == 120 ? 20'hef37d : QINDEX == 112 ? 20'hed77e : 20'he437f)};
        chroma_levels[383] = {20'hf6f7f, (QINDEX == 96 ? 20'he877f : QINDEX == 120 ? 20'hef77f : QINDEX == 112 ? 20'hedb80 : 20'he4780)};
        chroma_levels[384] = {20'hf6f7f, (QINDEX == 96 ? 20'he8b80 : QINDEX == 120 ? 20'hefb81 : QINDEX == 112 ? 20'hedb80 : 20'he4780)};
        chroma_levels[385] = {20'hf7383, (QINDEX == 96 ? 20'he8f82 : QINDEX == 120 ? 20'hefb81 : QINDEX == 112 ? 20'hedf81 : 20'he4b81)};
        chroma_levels[386] = {20'hf7383, (QINDEX == 96 ? 20'he8f82 : QINDEX == 120 ? 20'heff83 : QINDEX == 112 ? 20'hedf81 : 20'he4f82)};
        chroma_levels[387] = {20'hf7383, (QINDEX == 96 ? 20'he9383 : QINDEX == 120 ? 20'heff83 : QINDEX == 112 ? 20'hee383 : 20'he5383)};
        chroma_levels[388] = {20'hf7786, (QINDEX == 96 ? 20'he9784 : QINDEX == 120 ? 20'hf0385 : QINDEX == 112 ? 20'hee785 : 20'he5784)};
        chroma_levels[389] = {20'hf7786, (QINDEX == 96 ? 20'he9b86 : QINDEX == 120 ? 20'hf0385 : QINDEX == 112 ? 20'hee785 : 20'he5b85)};
        chroma_levels[390] = {20'hf7786, (QINDEX == 96 ? 20'he9b86 : QINDEX == 120 ? 20'hf0787 : QINDEX == 112 ? 20'heeb87 : 20'he5f87)};
        chroma_levels[391] = {20'hf7786, (QINDEX == 96 ? 20'he9f87 : QINDEX == 120 ? 20'hf0787 : QINDEX == 112 ? 20'heeb87 : 20'he5f87)};
        chroma_levels[392] = {20'hf7b8a, (QINDEX == 96 ? 20'hea388 : QINDEX == 120 ? 20'hf0b89 : QINDEX == 112 ? 20'heef88 : 20'he6388)};
        chroma_levels[393] = {20'hf7b8a, (QINDEX == 96 ? 20'hea78a : QINDEX == 120 ? 20'hf0b89 : QINDEX == 112 ? 20'heef88 : 20'he6789)};
        chroma_levels[394] = {20'hf7b8a, (QINDEX == 96 ? 20'hea78a : QINDEX == 120 ? 20'hf0f8b : QINDEX == 112 ? 20'hef38a : 20'he6b8a)};
        chroma_levels[395] = {20'hf7f8d, (QINDEX == 96 ? 20'heab8b : QINDEX == 120 ? 20'hf0f8b : QINDEX == 112 ? 20'hef78c : 20'he6f8b)};
        chroma_levels[396] = {20'hf7f8d, (QINDEX == 96 ? 20'heaf8d : QINDEX == 120 ? 20'hf138d : QINDEX == 112 ? 20'hef78c : 20'he738c)};
        chroma_levels[397] = {20'hf7f8d, (QINDEX == 96 ? 20'heaf8d : QINDEX == 120 ? 20'hf138d : QINDEX == 112 ? 20'hefb8e : 20'he778e)};
        chroma_levels[398] = {20'hf7f8d, (QINDEX == 96 ? 20'heb38e : QINDEX == 120 ? 20'hf178f : QINDEX == 112 ? 20'hefb8e : 20'he778e)};
        chroma_levels[399] = {20'hf8391, (QINDEX == 96 ? 20'heb78f : QINDEX == 120 ? 20'hf178f : QINDEX == 112 ? 20'heff8f : 20'he7b8f)};
        chroma_levels[400] = {20'hf8391, (QINDEX == 96 ? 20'hebb91 : QINDEX == 120 ? 20'hf1b91 : QINDEX == 112 ? 20'heff8f : 20'he7f90)};
        chroma_levels[401] = {20'hf8391, (QINDEX == 96 ? 20'hebb91 : QINDEX == 120 ? 20'hf1b91 : QINDEX == 112 ? 20'hf0391 : 20'he8391)};
        chroma_levels[402] = {20'hf8794, (QINDEX == 96 ? 20'hebf92 : QINDEX == 120 ? 20'hf1f93 : QINDEX == 112 ? 20'hf0793 : 20'he8792)};
        chroma_levels[403] = {20'hf8794, (QINDEX == 96 ? 20'hec393 : QINDEX == 120 ? 20'hf1f93 : QINDEX == 112 ? 20'hf0793 : 20'he8b93)};
        chroma_levels[404] = {20'hf8794, (QINDEX == 96 ? 20'hec795 : QINDEX == 120 ? 20'hf2394 : QINDEX == 112 ? 20'hf0b95 : 20'he8f95)};
        chroma_levels[405] = {20'hf8794, (QINDEX == 96 ? 20'hec795 : QINDEX == 120 ? 20'hf2394 : QINDEX == 112 ? 20'hf0b95 : 20'he9396)};
        chroma_levels[406] = {20'hf8b98, (QINDEX == 96 ? 20'hecb96 : QINDEX == 120 ? 20'hf2796 : QINDEX == 112 ? 20'hf0f96 : 20'he9396)};
        chroma_levels[407] = {20'hf8b98, (QINDEX == 96 ? 20'hecf97 : QINDEX == 120 ? 20'hf2796 : QINDEX == 112 ? 20'hf0f96 : 20'he9797)};
        chroma_levels[408] = {20'hf8b98, (QINDEX == 96 ? 20'hed399 : QINDEX == 120 ? 20'hf2b98 : QINDEX == 112 ? 20'hf1398 : 20'he9b98)};
        chroma_levels[409] = {20'hf8f9b, (QINDEX == 96 ? 20'hed399 : QINDEX == 120 ? 20'hf2f9a : QINDEX == 112 ? 20'hf179a : 20'he9f99)};
        chroma_levels[410] = {20'hf8f9b, (QINDEX == 96 ? 20'hed79a : QINDEX == 120 ? 20'hf2f9a : QINDEX == 112 ? 20'hf179a : 20'hea39a)};
        chroma_levels[411] = {20'hf8f9b, (QINDEX == 96 ? 20'hedb9b : QINDEX == 120 ? 20'hf339c : QINDEX == 112 ? 20'hf1b9b : 20'hea79b)};
        chroma_levels[412] = {20'hf8f9b, (QINDEX == 96 ? 20'hedb9b : QINDEX == 120 ? 20'hf339c : QINDEX == 112 ? 20'hf1b9b : 20'heab9d)};
        chroma_levels[413] = {20'hf939f, (QINDEX == 96 ? 20'hedf9d : QINDEX == 120 ? 20'hf379e : QINDEX == 112 ? 20'hf1f9d : 20'heab9d)};
        chroma_levels[414] = {20'hf939f, (QINDEX == 96 ? 20'hee39e : QINDEX == 120 ? 20'hf379e : QINDEX == 112 ? 20'hf239f : 20'heaf9e)};
        chroma_levels[415] = {20'hf939f, (QINDEX == 96 ? 20'hee7a0 : QINDEX == 120 ? 20'hf3ba0 : QINDEX == 112 ? 20'hf239f : 20'heb39f)};
        chroma_levels[416] = {20'hf97a2, (QINDEX == 96 ? 20'hee7a0 : QINDEX == 120 ? 20'hf3ba0 : QINDEX == 112 ? 20'hf27a1 : 20'heb7a0)};
        chroma_levels[417] = {20'hf97a2, (QINDEX == 96 ? 20'heeba1 : QINDEX == 120 ? 20'hf3fa2 : QINDEX == 112 ? 20'hf27a1 : 20'hebba1)};
        chroma_levels[418] = {20'hf97a2, (QINDEX == 96 ? 20'heefa2 : QINDEX == 120 ? 20'hf3fa2 : QINDEX == 112 ? 20'hf2ba2 : 20'hebfa2)};
        chroma_levels[419] = {20'hf97a2, (QINDEX == 96 ? 20'hef3a4 : QINDEX == 120 ? 20'hf43a4 : QINDEX == 112 ? 20'hf2ba2 : 20'hec3a4)};
        chroma_levels[420] = {20'hf9ba5, (QINDEX == 96 ? 20'hef3a4 : QINDEX == 120 ? 20'hf43a4 : QINDEX == 112 ? 20'hf2fa4 : 20'hec3a4)};
        chroma_levels[421] = {20'hf9ba5, (QINDEX == 96 ? 20'hef7a5 : QINDEX == 120 ? 20'hf47a6 : QINDEX == 112 ? 20'hf33a6 : 20'hec7a5)};
        chroma_levels[422] = {20'hf9ba5, (QINDEX == 96 ? 20'hefba6 : QINDEX == 120 ? 20'hf47a6 : QINDEX == 112 ? 20'hf33a6 : 20'hecba6)};
        chroma_levels[423] = {20'hf9fa9, (QINDEX == 96 ? 20'heffa8 : QINDEX == 120 ? 20'hf4ba8 : QINDEX == 112 ? 20'hf37a8 : 20'hecfa7)};
        chroma_levels[424] = {20'hf9fa9, (QINDEX == 96 ? 20'heffa8 : QINDEX == 120 ? 20'hf4ba8 : QINDEX == 112 ? 20'hf37a8 : 20'hed3a8)};
        chroma_levels[425] = {20'hf9fa9, (QINDEX == 96 ? 20'hf03a9 : QINDEX == 120 ? 20'hf4faa : QINDEX == 112 ? 20'hf3ba9 : 20'hed7a9)};
        chroma_levels[426] = {20'hf9fa9, (QINDEX == 96 ? 20'hf07aa : QINDEX == 120 ? 20'hf4faa : QINDEX == 112 ? 20'hf3ba9 : 20'hedbaa)};
        chroma_levels[427] = {20'hfa3ac, (QINDEX == 96 ? 20'hf0bac : QINDEX == 120 ? 20'hf53ab : QINDEX == 112 ? 20'hf3fab : 20'hedfac)};
        chroma_levels[428] = {20'hfa3ac, (QINDEX == 96 ? 20'hf0bac : QINDEX == 120 ? 20'hf53ab : QINDEX == 112 ? 20'hf43ad : 20'hedfac)};
        chroma_levels[429] = {20'hfa3ac, (QINDEX == 96 ? 20'hf0fad : QINDEX == 120 ? 20'hf57ad : QINDEX == 112 ? 20'hf43ad : 20'hee3ad)};
        chroma_levels[430] = {20'hfa7b0, (QINDEX == 96 ? 20'hf13af : QINDEX == 120 ? 20'hf57ad : QINDEX == 112 ? 20'hf47af : 20'hee7ae)};
        chroma_levels[431] = {20'hfa7b0, (QINDEX == 96 ? 20'hf13af : QINDEX == 120 ? 20'hf5baf : QINDEX == 112 ? 20'hf47af : 20'heebaf)};
        chroma_levels[432] = {20'hfa7b0, (QINDEX == 96 ? 20'hf17b0 : QINDEX == 120 ? 20'hf5baf : QINDEX == 112 ? 20'hf4bb0 : 20'heefb0)};
        chroma_levels[433] = {20'hfa7b0, (QINDEX == 96 ? 20'hf1bb1 : QINDEX == 120 ? 20'hf5fb1 : QINDEX == 112 ? 20'hf4bb0 : 20'hef3b1)};
        chroma_levels[434] = {20'hfabb3, (QINDEX == 96 ? 20'hf1fb3 : QINDEX == 120 ? 20'hf5fb1 : QINDEX == 112 ? 20'hf4fb2 : 20'hef7b3)};
        chroma_levels[435] = {20'hfabb3, (QINDEX == 96 ? 20'hf1fb3 : QINDEX == 120 ? 20'hf63b3 : QINDEX == 112 ? 20'hf53b4 : 20'hef7b3)};
        chroma_levels[436] = {20'hfabb3, (QINDEX == 96 ? 20'hf23b4 : QINDEX == 120 ? 20'hf67b5 : QINDEX == 112 ? 20'hf53b4 : 20'hefbb4)};
        chroma_levels[437] = {20'hfafb7, (QINDEX == 96 ? 20'hf27b5 : QINDEX == 120 ? 20'hf67b5 : QINDEX == 112 ? 20'hf57b5 : 20'heffb5)};
        chroma_levels[438] = {20'hfafb7, (QINDEX == 96 ? 20'hf2bb7 : QINDEX == 120 ? 20'hf6bb7 : QINDEX == 112 ? 20'hf57b5 : 20'hf03b6)};
        chroma_levels[439] = {20'hfafb7, (QINDEX == 96 ? 20'hf2bb7 : QINDEX == 120 ? 20'hf6bb7 : QINDEX == 112 ? 20'hf5bb7 : 20'hf07b7)};
        chroma_levels[440] = {20'hfafb7, (QINDEX == 96 ? 20'hf2fb8 : QINDEX == 120 ? 20'hf6fb9 : QINDEX == 112 ? 20'hf5fb9 : 20'hf0bb8)};
        chroma_levels[441] = {20'hfb3ba, (QINDEX == 96 ? 20'hf33b9 : QINDEX == 120 ? 20'hf6fb9 : QINDEX == 112 ? 20'hf5fb9 : 20'hf0fba)};
        chroma_levels[442] = {20'hfb3ba, (QINDEX == 96 ? 20'hf37bb : QINDEX == 120 ? 20'hf73bb : QINDEX == 112 ? 20'hf63bb : 20'hf0fba)};
        chroma_levels[443] = {20'hfb3ba, (QINDEX == 96 ? 20'hf37bb : QINDEX == 120 ? 20'hf73bb : QINDEX == 112 ? 20'hf63bb : 20'hf13bb)};
        chroma_levels[444] = {20'hfb7be, (QINDEX == 96 ? 20'hf3bbc : QINDEX == 120 ? 20'hf77bd : QINDEX == 112 ? 20'hf67bc : 20'hf17bc)};
        chroma_levels[445] = {20'hfb7be, (QINDEX == 96 ? 20'hf3fbd : QINDEX == 120 ? 20'hf77bd : QINDEX == 112 ? 20'hf67bc : 20'hf1bbd)};
        chroma_levels[446] = {20'hfb7be, (QINDEX == 96 ? 20'hf3fbd : QINDEX == 120 ? 20'hf7bbf : QINDEX == 112 ? 20'hf6bbe : 20'hf1fbe)};
        chroma_levels[447] = {20'hfb7be, (QINDEX == 96 ? 20'hf43bf : QINDEX == 120 ? 20'hf7bbf : QINDEX == 112 ? 20'hf6fc0 : 20'hf23bf)};
        chroma_levels[448] = {20'hfbbc1, (QINDEX == 96 ? 20'hf47c0 : QINDEX == 120 ? 20'hf7fc1 : QINDEX == 112 ? 20'hf6fc0 : 20'hf27c0)};
        chroma_levels[449] = {20'hfbbc1, (QINDEX == 96 ? 20'hf4bc2 : QINDEX == 120 ? 20'hf7fc1 : QINDEX == 112 ? 20'hf73c2 : 20'hf2bc2)};
        chroma_levels[450] = {20'hfbbc1, (QINDEX == 96 ? 20'hf4bc2 : QINDEX == 120 ? 20'hf83c3 : QINDEX == 112 ? 20'hf73c2 : 20'hf2bc2)};
        chroma_levels[451] = {20'hfbfc5, (QINDEX == 96 ? 20'hf4fc3 : QINDEX == 120 ? 20'hf83c3 : QINDEX == 112 ? 20'hf77c3 : 20'hf2fc3)};
        chroma_levels[452] = {20'hfbfc5, (QINDEX == 96 ? 20'hf53c4 : QINDEX == 120 ? 20'hf87c4 : QINDEX == 112 ? 20'hf77c3 : 20'hf33c4)};
        chroma_levels[453] = {20'hfbfc5, (QINDEX == 96 ? 20'hf57c6 : QINDEX == 120 ? 20'hf87c4 : QINDEX == 112 ? 20'hf7bc5 : 20'hf37c5)};
        chroma_levels[454] = {20'hfbfc5, (QINDEX == 96 ? 20'hf57c6 : QINDEX == 120 ? 20'hf8bc6 : QINDEX == 112 ? 20'hf7fc7 : 20'hf3bc6)};
        chroma_levels[455] = {20'hfc3c8, (QINDEX == 96 ? 20'hf5bc7 : QINDEX == 120 ? 20'hf8bc6 : QINDEX == 112 ? 20'hf7fc7 : 20'hf3fc7)};
        chroma_levels[456] = {20'hfc3c8, (QINDEX == 96 ? 20'hf5fc8 : QINDEX == 120 ? 20'hf8fc8 : QINDEX == 112 ? 20'hf83c9 : 20'hf43c9)};
        chroma_levels[457] = {20'hfc3c8, (QINDEX == 96 ? 20'hf63ca : QINDEX == 120 ? 20'hf8fc8 : QINDEX == 112 ? 20'hf83c9 : 20'hf43c9)};
        chroma_levels[458] = {20'hfc7cc, (QINDEX == 96 ? 20'hf63ca : QINDEX == 120 ? 20'hf93ca : QINDEX == 112 ? 20'hf87ca : 20'hf47ca)};
        chroma_levels[459] = {20'hfc7cc, (QINDEX == 96 ? 20'hf67cb : QINDEX == 120 ? 20'hf93ca : QINDEX == 112 ? 20'hf87ca : 20'hf4bcb)};
        chroma_levels[460] = {20'hfc7cc, (QINDEX == 96 ? 20'hf6bcc : QINDEX == 120 ? 20'hf97cc : QINDEX == 112 ? 20'hf8bcc : 20'hf4fcc)};
        chroma_levels[461] = {20'hfc7cc, (QINDEX == 96 ? 20'hf6fce : QINDEX == 120 ? 20'hf9bce : QINDEX == 112 ? 20'hf8fce : 20'hf53cd)};
        chroma_levels[462] = {20'hfcbcf, (QINDEX == 96 ? 20'hf6fce : QINDEX == 120 ? 20'hf9bce : QINDEX == 112 ? 20'hf8fce : 20'hf57ce)};
        chroma_levels[463] = {20'hfcbcf, (QINDEX == 96 ? 20'hf73cf : QINDEX == 120 ? 20'hf9fd0 : QINDEX == 112 ? 20'hf93d0 : 20'hf5bd0)};
        chroma_levels[464] = {20'hfcbcf, (QINDEX == 96 ? 20'hf77d0 : QINDEX == 120 ? 20'hf9fd0 : QINDEX == 112 ? 20'hf93d0 : 20'hf5fd1)};
        chroma_levels[465] = {20'hfcfd3, (QINDEX == 96 ? 20'hf77d0 : QINDEX == 120 ? 20'hfa3d2 : QINDEX == 112 ? 20'hf97d1 : 20'hf5fd1)};
        chroma_levels[466] = {20'hfcfd3, (QINDEX == 96 ? 20'hf7bd2 : QINDEX == 120 ? 20'hfa3d2 : QINDEX == 112 ? 20'hf9bd3 : 20'hf63d2)};
        chroma_levels[467] = {20'hfcfd3, (QINDEX == 96 ? 20'hf7fd3 : QINDEX == 120 ? 20'hfa7d4 : QINDEX == 112 ? 20'hf9bd3 : 20'hf67d3)};
        chroma_levels[468] = {20'hfcfd3, (QINDEX == 96 ? 20'hf83d5 : QINDEX == 120 ? 20'hfa7d4 : QINDEX == 112 ? 20'hf9fd5 : 20'hf6bd4)};
        chroma_levels[469] = {20'hfd3d6, (QINDEX == 96 ? 20'hf83d5 : QINDEX == 120 ? 20'hfabd6 : QINDEX == 112 ? 20'hf9fd5 : 20'hf6fd5)};
        chroma_levels[470] = {20'hfd3d6, (QINDEX == 96 ? 20'hf87d6 : QINDEX == 120 ? 20'hfabd6 : QINDEX == 112 ? 20'hfa3d6 : 20'hf73d6)};
        chroma_levels[471] = {20'hfd3d6, (QINDEX == 96 ? 20'hf8bd7 : QINDEX == 120 ? 20'hfafd8 : QINDEX == 112 ? 20'hfa3d6 : 20'hf77d8)};
        chroma_levels[472] = {20'hfd7da, (QINDEX == 96 ? 20'hf8fd9 : QINDEX == 120 ? 20'hfafd8 : QINDEX == 112 ? 20'hfa7d8 : 20'hf77d8)};
        chroma_levels[473] = {20'hfd7da, (QINDEX == 96 ? 20'hf8fd9 : QINDEX == 120 ? 20'hfb3da : QINDEX == 112 ? 20'hfabda : 20'hf7bd9)};
        chroma_levels[474] = {20'hfd7da, (QINDEX == 96 ? 20'hf93da : QINDEX == 120 ? 20'hfb3da : QINDEX == 112 ? 20'hfabda : 20'hf7fda)};
        chroma_levels[475] = {20'hfd7da, (QINDEX == 96 ? 20'hf97db : QINDEX == 120 ? 20'hfb7dc : QINDEX == 112 ? 20'hfafdc : 20'hf83db)};
        chroma_levels[476] = {20'hfdbdd, (QINDEX == 96 ? 20'hf9bdd : QINDEX == 120 ? 20'hfb7dc : QINDEX == 112 ? 20'hfafdc : 20'hf87dc)};
        chroma_levels[477] = {20'hfdbdd, (QINDEX == 96 ? 20'hf9bdd : QINDEX == 120 ? 20'hfbbdd : QINDEX == 112 ? 20'hfb3dd : 20'hf8bdd)};
        chroma_levels[478] = {20'hfdbdd, (QINDEX == 96 ? 20'hf9fde : QINDEX == 120 ? 20'hfbbdd : QINDEX == 112 ? 20'hfb3dd : 20'hf8fdf)};
        chroma_levels[479] = {20'hfdfe1, (QINDEX == 96 ? 20'hfa3df : QINDEX == 120 ? 20'hfbfdf : QINDEX == 112 ? 20'hfb7df : 20'hf93e0)};
        chroma_levels[480] = {20'hfdfe1, (QINDEX == 96 ? 20'hfa3df : QINDEX == 120 ? 20'hfbfdf : QINDEX == 112 ? 20'hfbbe1 : 20'hf93e0)};
        chroma_levels[481] = {20'hfdfe1, (QINDEX == 96 ? 20'hfa7e1 : QINDEX == 120 ? 20'hfc3e1 : QINDEX == 112 ? 20'hfbbe1 : 20'hf97e1)};
        chroma_levels[482] = {20'hfdfe1, (QINDEX == 96 ? 20'hfabe2 : QINDEX == 120 ? 20'hfc3e1 : QINDEX == 112 ? 20'hfbfe3 : 20'hf9be2)};
        chroma_levels[483] = {20'hfe3e4, (QINDEX == 96 ? 20'hfafe3 : QINDEX == 120 ? 20'hfc7e3 : QINDEX == 112 ? 20'hfbfe3 : 20'hf9fe3)};
        chroma_levels[484] = {20'hfe3e4, (QINDEX == 96 ? 20'hfafe3 : QINDEX == 120 ? 20'hfc7e3 : QINDEX == 112 ? 20'hfc3e4 : 20'hfa3e4)};
        chroma_levels[485] = {20'hfe3e4, (QINDEX == 96 ? 20'hfb3e5 : QINDEX == 120 ? 20'hfcbe5 : QINDEX == 112 ? 20'hfc3e4 : 20'hfa7e5)};
        chroma_levels[486] = {20'hfe7e8, (QINDEX == 96 ? 20'hfb7e6 : QINDEX == 120 ? 20'hfcfe7 : QINDEX == 112 ? 20'hfc7e6 : 20'hfabe7)};
        chroma_levels[487] = {20'hfe7e8, (QINDEX == 96 ? 20'hfbbe8 : QINDEX == 120 ? 20'hfcfe7 : QINDEX == 112 ? 20'hfcbe8 : 20'hfabe7)};
        chroma_levels[488] = {20'hfe7e8, (QINDEX == 96 ? 20'hfbbe8 : QINDEX == 120 ? 20'hfd3e9 : QINDEX == 112 ? 20'hfcbe8 : 20'hfafe8)};
        chroma_levels[489] = {20'hfe7e8, (QINDEX == 96 ? 20'hfbfe9 : QINDEX == 120 ? 20'hfd3e9 : QINDEX == 112 ? 20'hfcfe9 : 20'hfb3e9)};
        chroma_levels[490] = {20'hfebeb, (QINDEX == 96 ? 20'hfc3ea : QINDEX == 120 ? 20'hfd7eb : QINDEX == 112 ? 20'hfcfe9 : 20'hfb7ea)};
        chroma_levels[491] = {20'hfebeb, (QINDEX == 96 ? 20'hfc7ec : QINDEX == 120 ? 20'hfd7eb : QINDEX == 112 ? 20'hfd3eb : 20'hfbbeb)};
        chroma_levels[492] = {20'hfebeb, (QINDEX == 96 ? 20'hfc7ec : QINDEX == 120 ? 20'hfdbed : QINDEX == 112 ? 20'hfd3eb : 20'hfbfec)};
        chroma_levels[493] = {20'hfefef, (QINDEX == 96 ? 20'hfcbed : QINDEX == 120 ? 20'hfdbed : QINDEX == 112 ? 20'hfd7ed : 20'hfc3ee)};
        chroma_levels[494] = {20'hfefef, (QINDEX == 96 ? 20'hfcfee : QINDEX == 120 ? 20'hfdfef : QINDEX == 112 ? 20'hfdbef : 20'hfc3ee)};
        chroma_levels[495] = {20'hfefef, (QINDEX == 96 ? 20'hfd3f0 : QINDEX == 120 ? 20'hfdfef : QINDEX == 112 ? 20'hfdbef : 20'hfc7ef)};
        chroma_levels[496] = {20'hfefef, (QINDEX == 96 ? 20'hfd3f0 : QINDEX == 120 ? 20'hfe3f1 : QINDEX == 112 ? 20'hfdff0 : 20'hfcbf0)};
        chroma_levels[497] = {20'hff3f2, (QINDEX == 96 ? 20'hfd7f1 : QINDEX == 120 ? 20'hfe3f1 : QINDEX == 112 ? 20'hfdff0 : 20'hfcff1)};
        chroma_levels[498] = {20'hff3f2, (QINDEX == 96 ? 20'hfdbf2 : QINDEX == 120 ? 20'hfe7f3 : QINDEX == 112 ? 20'hfe3f2 : 20'hfd3f2)};
        chroma_levels[499] = {20'hff3f2, (QINDEX == 96 ? 20'hfdbf2 : QINDEX == 120 ? 20'hfe7f3 : QINDEX == 112 ? 20'hfe7f4 : 20'hfd7f3)};
        chroma_levels[500] = {20'hff7f6, (QINDEX == 96 ? 20'hfdff4 : QINDEX == 120 ? 20'hfebf4 : QINDEX == 112 ? 20'hfe7f4 : 20'hfdbf4)};
        chroma_levels[501] = {20'hff7f6, (QINDEX == 96 ? 20'hfe3f5 : QINDEX == 120 ? 20'hfebf4 : QINDEX == 112 ? 20'hfebf6 : 20'hfdff6)};
        chroma_levels[502] = {20'hff7f6, (QINDEX == 96 ? 20'hfe7f7 : QINDEX == 120 ? 20'hfeff6 : QINDEX == 112 ? 20'hfebf6 : 20'hfdff6)};
        chroma_levels[503] = {20'hff7f6, (QINDEX == 96 ? 20'hfe7f7 : QINDEX == 120 ? 20'hfeff6 : QINDEX == 112 ? 20'hfeff7 : 20'hfe3f7)};
        chroma_levels[504] = {20'hffbf9, (QINDEX == 96 ? 20'hfebf8 : QINDEX == 120 ? 20'hff3f8 : QINDEX == 112 ? 20'hfeff7 : 20'hfe7f8)};
        chroma_levels[505] = {20'hffbf9, (QINDEX == 96 ? 20'hfeff9 : QINDEX == 120 ? 20'hff3f8 : QINDEX == 112 ? 20'hff3f9 : 20'hfebf9)};
        chroma_levels[506] = {20'hffbf9, (QINDEX == 96 ? 20'hff3fb : QINDEX == 120 ? 20'hff7fa : QINDEX == 112 ? 20'hff7fb : 20'hfeffa)};
        chroma_levels[507] = {20'hffffd, (QINDEX == 96 ? 20'hff3fb : QINDEX == 120 ? 20'hff7fa : QINDEX == 112 ? 20'hff7fb : 20'hff3fb)};
        chroma_levels[508] = {20'hffffd, (QINDEX == 96 ? 20'hff7fc : QINDEX == 120 ? 20'hffbfc : QINDEX == 112 ? 20'hffbfd : 20'hff7fd)};
        chroma_levels[509] = {20'hffffd, (QINDEX == 96 ? 20'hffbfd : QINDEX == 120 ? 20'hffbfc : QINDEX == 112 ? 20'hffbfd : 20'hff7fd)};
        chroma_levels[510] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
        chroma_levels[511] = {20'h00000, (QINDEX == 96 ? 20'h00000 : QINDEX == 120 ? 20'h00000 : QINDEX == 112 ? 20'h00000 : 20'h00000)};
    end
    logic signed [8:0] mean;
    logic signed [9:0] uv_level, uv_delta;
    logic [39:0] chroma_word;
    logic use_coarse;
    always_ff @(posedge clk) begin
        if (chroma && row_valid)
            mean <= $signed({1'b0,pixels[7:0]}) - $signed({1'b0, dc_pixel});
        chroma_word <= chroma_levels[mean[8:0]];
        use_coarse <= coarse;
    end
    assign {uv_level,uv_delta} = use_coarse ? chroma_word[39:20] : chroma_word[19:0];

    // All transform passes use the pinned, pipelined libaom butterflies.
    // A separate vertical/horizontal phase lets synthesis remove unused
    // outputs of the forward transform and unused inputs of the inverse.
    logic [4:0] issue;
    // Put (row, column) in bank (row+column) mod 16, at address column.
    // A row write and a column read each touch all 16 banks once.
    // COLUMN only issues when !store, so both phases can use the same rotator.
    wire [3:0] residual_shift = store ? store_y_neg : issue[3:0];
    wire [8:0] residual_bank_read [0:15];
    wire [8:0] residual_column [0:15];

    // Intra prediction uses one DC per block. Store the residual once
    // so the FDCT request path has no subtractor after its read rotator.
    
    wire [143:0] residual_rotate_in;

    for (genvar b=0; b<16; b++) begin : residual_banks
        localparam logic [3:0] BANK = b;
        wire [3:0] write_column = BANK + store_y_neg;
        (* ram_style="distributed", syn_ramstyle="distributed" *)
        logic [8:0] samples [0:15];

        always_ff @(posedge clk)
            if (store) samples[write_column] <= residual_column[b];
        assign residual_bank_read[b] = samples[issue[3:0]];
        assign residual_rotate_in[b*9+:9] = store ? src_q[b*9+:9] : residual_bank_read[b];
    end

    // Explicit barrel stages avoid cross-generate references in Synplify.
    wire [143:0] rot0 = residual_shift[0] ? {residual_rotate_in[8:0], residual_rotate_in[143:9]} : residual_rotate_in;
    wire [143:0] rot1 = residual_shift[1] ? {rot0[17:0], rot0[143:18]} : rot0;
    wire [143:0] rot2 = residual_shift[2] ? {rot1[35:0], rot1[143:36]} : rot1;
    wire [143:0] residual_rotate_out = residual_shift[3] ? {rot2[71:0], rot2[143:72]} : rot2;
    for (genvar r=0; r<16; r++) begin : residual_rows
        assign residual_column[r] = residual_rotate_out[r*9+:9];
    end
    logic [3:0] retired;

    wire aq_edge_mode = aq_mode[1];
    wire aq_strong = aq_mode[2];
    wire aq_spare_dc = aq_mode[0];
    wire aq_extra_dc = 1'b0;
    wire aq_midband = 1'b0;
    wire aq_mild = 1'b0;
    wire aq_long = 1'b0;

    // Sparse coherent contrast at each native block. Two left and two
    // right taps per row. The maximum signed excursion is 8,160.
    logic [8:0] aq_left,aq_right;
    logic [3:0] aq_row;
    logic aq_valid;
    logic signed [14:0] aq_dx,aq_dy;
    wire signed [14:0] aq_lr = $signed({6'b0,aq_right})-$signed({6'b0,aq_left});
    wire signed [14:0] aq_total = $signed({6'b0,aq_right})+$signed({6'b0,aq_left});
    logic aq_edge,aq_flat;
    always_ff @(posedge clk) begin
        aq_valid <= !reset && state == LOAD && row_valid && !chroma;
        aq_left <= 9'(pixels[8+:8])+9'(pixels[40+:8]);
        aq_right <= 9'(pixels[80+:8])+9'(pixels[112+:8]);
        aq_row <= load_y;
        if (aq_valid) begin
            aq_dx <= (aq_row==0 ? 15'sd0 : aq_dx) + aq_lr;
            aq_dy <= (aq_row==0 ? 15'sd0 : aq_dy) + (aq_row[3] ? aq_total : -aq_total);
        end
        aq_edge <= aq_dx >= 15'sd768 || aq_dx <= -15'sd768 || aq_dy >= 15'sd768 || aq_dy <= -15'sd768;
        aq_flat <= aq_dx < 15'sd192 && aq_dx > -15'sd192 && aq_dy < 15'sd192 && aq_dy > -15'sd192;
    end
    logic [3:0] rate_limit;
    logic [9:0] ac_floor,dc_floor,uv_floor,mid_floor;
    always_comb begin
        case(rate_limit)
            4'd0: begin ac_floor=0; mid_floor=0; dc_floor=0; uv_floor=0; end
            4'd1: begin ac_floor=1; mid_floor=1; dc_floor=0; uv_floor=0; end
            4'd2: begin ac_floor=2; mid_floor=2; dc_floor=0; uv_floor=0; end
            4'd3: begin ac_floor=3; mid_floor=3; dc_floor=0; uv_floor=1; end
            4'd4: begin ac_floor=5; mid_floor=4; dc_floor=0; uv_floor=1; end
            4'd5: begin ac_floor=7; mid_floor=6; dc_floor=0; uv_floor=1; end
            4'd6: begin ac_floor=10; mid_floor=8; dc_floor=0; uv_floor=1; end
            4'd7: begin ac_floor=14; mid_floor=11; dc_floor=0; uv_floor=2; end
            4'd8: begin ac_floor=19; mid_floor=15; dc_floor=0; uv_floor=2; end
            4'd9: begin ac_floor=26; mid_floor=20; dc_floor=1; uv_floor=2; end
            4'd10: begin ac_floor=36; mid_floor=27; dc_floor=1; uv_floor=3; end
            4'd11: begin ac_floor=52; mid_floor=39; dc_floor=2; uv_floor=4; end
            4'd12: begin ac_floor=80; mid_floor=60; dc_floor=3; uv_floor=6; end
            4'd13: begin ac_floor=128; mid_floor=96; dc_floor=6; uv_floor=10; end
            4'd14: begin ac_floor=256; mid_floor=192; dc_floor=14; uv_floor=20; end
            default: begin ac_floor=511; mid_floor=384; dc_floor=511; uv_floor=511; end
        endcase
    end
    logic [3:0] key_row_issue, quantized_row;
    logic [2:0] ir_row;
    assign f_request = !reset && ((state == COLUMN && !store && issue<16) ||
                                  (state == ROW_PASS && issue<8));
    assign f_row = state == ROW_PASS;
    // When every coded row contains only its first coefficient the row
    // inverse is constant across x. The 16 column inputs are then identical.
    // Track the retained, clipped levels, never the unquantized coefficients.
    logic horizontal_ac;
    // Every column of LAST has its own clipped prediction.
    wire single_column = 1'b0;
    wire final_column = single_column || (&retired);
    // Inverse issue consumes only committed level rows or completed columns.
    assign i_request = !reset && ((state == INVERSE && (single_column ? issue==0 : issue<16)) ||
                                   (state == ROW_PASS && key_row_issue < quantized_row));
    wire f_issue = f_request && f_ready;
    wire i_issue = i_request && i_ready;
    assign q_dc = retired == 0;
    logic signed [13:0] vertical [0:15][0:7];
    logic signed [15:0] horizontal [0:7][0:15];
    wire [79:0] packed_levels;
    (* ram_style="distributed" *) logic [79:0] levels [0:7];
    function automatic logic signed [17:0] shift2(input logic signed [17:0] x);
        return 18'((19'(x)+19'sd2) >>> 2);
    endfunction
    // The host selects the key cadence and invalidation policy.
    assign changed = 1'b0;
    wire pixel_pass = state == INVERSE;
    wire signed [12:0] delta [0:15];
    for (genvar j=0; j<16; j++) begin : vectors
        wire carry = pixel_pass ? i_result[j][3] : (&i_result[j][3:1]);
        wire [13:0] rounded_high = i_result[j][17:4] + 14'(carry);
        wire [1:0] rounded_low = i_result[j][3:2] + 2'(i_result[j][1]);
        wire clip_high = !i_result[j][17] && (&i_result[j][16:1]);
        assign delta[j] = rounded_high[12:0];
        always_ff @(posedge clk)
            if (state == ROW_PASS && i_out)
                horizontal[ir_row][j] <= clip_high ? 16'sd32767 : {rounded_high, rounded_low};
        assign f_data[j] = state == COLUMN ? 18'($signed(residual_column[j])) <<< 2 :
                                            18'(vertical[j][issue[2:0]]);
        if (j < 8) begin : low
            wire dc_pos = quantized_row==0 && j==0;
            wire axis = (j == 0 && quantized_row <= 2) ||
                        (j <= 2 && quantized_row == 0);
            wire favor_axis = (STREAM_ID < 2) && rate_limit >= 2 && axis;
            wire [4:0] level_diagonal = 5'(quantized_row) + 5'(j);
            wire favor_mid = STREAM_ID < 2 && rate_limit >= 3 && !axis && level_diagonal <= 4;
            wire [9:0] luma_floor = favor_axis ? ac_floor >> 1 : favor_mid ? mid_floor : ac_floor;
            wire [9:0] aq_dc = aq_spare_dc && inter && rate_limit!=15 ?
                dc_floor+(aq_extra_dc ? 10'd2 : 10'd1) : dc_floor;
            wire [9:0] aq_ac = aq_midband && level_diagonal <= 5 ?
                luma_floor - (luma_floor >> 2) : luma_floor;
            wire [9:0] strength_floor = dc_pos ? aq_dc : aq_ac;
            // Spend a small part of the coefficient budget on diagonal eight
            // while rate pressure is low. Use the original mask at higher pressure.
            wire within_band = level_diagonal <= 7 || ((rate_limit <= 4 || (aq_long && aq_edge)) && level_diagonal == 8);
            // The folded comparison is strict on either side of zero.
            wire level_negative = q_level[j][17];
            wire [16:0] folded_level = q_level[j][16:0] ^ {17{level_negative}};
            wire retain = within_band && rate_limit!=15 &&
                  ({folded_level, level_negative} > {7'd0, strength_floor, 1'b0});
            wire [4:0] diagonal = 5'(retired) + 5'(j);
            wire [8:0] floor_ac = diagonal >= 7 ? ((STREAM_ID == 2 && rate_limit <= 4) ? 9'd192 :
                                    (active_event ? 9'd300 : 9'd384)) :
                                  diagonal >= 4 ? (active_event ? 9'd134 : 9'd192) : 9'd68;
            assign q_cutoff[j] = floor_ac;
            assign packed_levels[j*10+:10] = retain ? q_level[j][9:0] : 10'd0;
            wire signed [9:0] code = levels[key_row_issue[2:0]][j*10+:10];
            always_ff @(posedge clk)
                if (state == COLUMN && f_out) vertical[retired][j] <= 14'(shift2(f_result[j]));
            assign i_data[j] = state == INVERSE ? 18'(horizontal[j][issue[3:0]]) : 18'(code);
        end else if (j == 8) begin : inverse_control
            // IDCT upper lanes are zero after preprocessing. Use two
            // spare operand bits for early tagging of the shared decode.
            assign i_data[j] = {16'd0, state == ROW_PASS, key_row_issue == 0};
        end else assign i_data[j] = 0;
    end
    always_ff @(posedge clk)
        if (q_out) levels[quantized_row[2:0]] <= packed_levels;

    always_ff @(posedge clk) begin
        if (reset || state == IDLE) horizontal_ac <= 0;
        else if (q_out && (|packed_levels[79:10])) horizontal_ac <= 1;
    end
    // IDCT results arrive one column at a time. Save just the two edges
    // needed for DC prediction. Chroma has a uniform reconstructed delta.
    logic signed [12:0] bottom [0:15], right [0:15];
    logic [3:0] coeff_y;
    always_ff @(posedge clk) if (state == INVERSE && i_out) begin
        bottom[retired] <= delta[15];
        if (final_column) for (int j=0; j<16; j++)
            right[j] <= delta[j];
    end
    function automatic logic [7:0] reconstruct(input logic signed [12:0] delta);
        logic [8:0] sum;
        logic negative, overflow;
        sum = {1'b0,delta[7:0]} + {1'b0,dc_pixel};
        negative = delta[12] && !(sum[8] && (&delta[11:8]));
        overflow = !delta[12] && (sum[8] || (|delta[11:8]));
        return (sum[7:0] & {8{!negative}}) | {8{overflow}};
    endfunction

    // Register reconstructed columns before publication to the write FIFO.
    function automatic logic [7:0] add_clip(input logic signed [12:0] d,
                                            input logic [7:0] p);
        logic signed [13:0] total;
        total = 14'(d) + $signed({6'b0,p});
        return total < 0 ? 8'd0 : total > 255 ? 8'd255 : total[7:0];
    endfunction
    always_ff @(posedge clk) begin
        update_valid <= !reset && state == INVERSE && i_out;
        if (state == INVERSE && i_out) begin
            update_x <= retired;
            for (int y=0; y<16; y++)
                updated[y*8+:8] <= add_clip(delta[y],
                    inter ? previous[retired][y*8+:8] : dc_pixel);
        end
    end

    wire keep_uv = rate_limit!=15 && ($signed(uv_level)>$signed(uv_floor) || $signed(uv_level)< -$signed(uv_floor));
    // Use the same sign-extended DC residual for each chroma strip.
    // Clip separately to match AV1 inter reconstruction at both extremes.
    always_ff @(posedge clk) begin
        if (level_valid && level_ready && chroma)
            for (int k=0;k<8;k++)
                uv_updated[8*k+:8]<=add_clip(keep_uv ? 13'(uv_delta) : 13'sd0,
                    inter ? uv_samples[8*k+:8] : dc_pixel);
    end
    assign level_valid = state == EMIT && !reset;
    assign start_ready = state == IDLE && !reset;
    assign result_valid = state == RESULT && !reset;
    assign level_values[287:144] = 0;
    for (genvar j=0; j<8; j++) begin : rows
        wire signed [9:0] luma = levels[coeff_y[2:0]][j*10+:10];
        assign level_values[j*18+:18] = chroma ?
            ((coeff_y==0 && j==0 && keep_uv) ? 18'(uv_level) : 18'd0) :
            (coeff_y < 8 ? 18'(luma) : 18'd0);
    end

    logic [7:0] bottom_pixel, right_pixel;
    logic add_edges;
    always_ff @(posedge clk) begin
        add_edges <= level_valid && level_ready;
        bottom_pixel <= reconstruct(chroma ? (keep_uv ? 13'(uv_delta) : 13'sd0) : bottom[single_column ? 4'd0 : coeff_y]);
        right_pixel <= reconstruct(chroma ? (keep_uv ? 13'(uv_delta) : 13'sd0) : right[coeff_y]);
        if (reset) state <= IDLE;
        else begin
            if (add_edges) begin
                // The edge sums are consumed as predictors only in all-intra key pictures.
                bottom_sum <= chroma ? {1'b0,bottom_pixel,3'b0} : bottom_sum + 12'(bottom_pixel);
                right_sum <= chroma ? {1'b0,right_pixel,3'b0} : right_sum + 12'(right_pixel);
            end
            case (state)
                IDLE: if (start_valid) begin
                    load_y <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    issue <= 0;
                    retired <= 0;
                    quantized_row <= 0;
                    key_row_issue <= 0;
                    rate_limit <= rate_diagonal;
                    ir_row <= 0;
                    coeff_y <= 0;
                    state <= LOAD;
                end
                LOAD: if (row_valid) begin
                    load_y <= load_y + 1'b1;
                    if (chroma || load_y == last) state <= chroma ? AVERAGE : COLUMN;
                end
                AVERAGE: state <= EMIT;
                COLUMN: begin
                    if (aq_edge_mode && issue == 4 && rate_diagonal != 15) begin
                        if (aq_edge && rate_diagonal > 0)
                            rate_limit <= rate_diagonal - ((aq_strong && rate_diagonal>=2) ? 4'd2 : 4'd1);
                        else if (aq_flat && !aq_mild && rate_diagonal < 14)
                            rate_limit <= rate_diagonal+1'b1;
                    end
                    if (f_issue) issue <= issue + 1'b1;
                    if (f_out) begin
                        retired <= retired + 1'b1;
                        if (&retired) begin
                            issue <= 0;
                            state <= ROW_PASS;
                        end
                    end
                end
                ROW_PASS: begin
                    if (i_issue) key_row_issue <= key_row_issue + 1'b1;
                    if (f_issue) issue <= issue + 1'b1;
                    if (f_out) retired <= retired + 1'b1;
                    if (q_out) begin
                        quantized_row <= quantized_row + 1'b1;
                    end
                    if (i_out) begin
                        ir_row <= ir_row + 1'b1;
                        if (ir_row == 7) begin
                            issue <= 0;
                            retired <= 0;
                            state <= INVERSE;
                        end
                    end
                end
                INVERSE: begin
                    if (i_issue) issue <= issue + 1'b1;
                    if (i_out) begin
                        retired <= retired + 1'b1;
                        if (final_column) state <= EMIT;
                    end
                end
                EMIT: if (level_ready) begin
                    coeff_y <= coeff_y + 1'b1;
                    if (coeff_y == last) state <= COMMIT;
                end
                COMMIT: state <= RESULT;
                RESULT: state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
