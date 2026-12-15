`timescale 1ns/1ps
// Single-plane worker with eight independent serial Q80 transform lanes.
// Each pass issues one coordinate across eight consecutive vectors per cycle.
module av1_block_recon_ddr #(
    // Optional lossy experiment. By default only provably uniform blocks
    // bypass the full transform.
    parameter bit APPROX_DC = 1'b0
) (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [63:0] source_address,
    input logic chroma, inter,
    input logic [7:0] dc_pixel,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic read_valid,
    input logic read_ready,
    output logic [63:0] read_address,
    input logic response_valid, response_error,
    output logic response_ready,
    input logic [127:0] response_source_pixels, response_reference_pixels,
    output logic write_valid,
    input logic write_ready,
    output logic [31:0] write_word,
    output logic [3:0] write_col, write_row,
    output logic level_valid,
    input logic level_ready,
    output logic [287:0] level_values,
    output logic result_valid, result_good,
    input logic result_ready,
    output logic [11:0] bottom_sum, right_sum
);
    typedef enum logic [3:0] {IDLE, REQUEST, RESPONSE, LOAD, APPLY, EMIT, LEVEL, RESULT,
                              CHECK_LAST, DECIDE, SUM, MEAN, LOOKUP, PRIME} state_t;
    state_t state;
    localparam logic [1:0] FWD_COL=0, FWD_ROW=1, INV_ROW=2, INV_COL=3;
    logic [1:0] pass;
    wire [3:0] last = chroma ? 4'd7 : 4'd15;
    wire [4:0] final_index = {!chroma,last};
    logic [3:0] load_row;
    logic load_half;
    logic [127:0] src, pred;
    logic [4:0] issue, retire;
    logic issued_all, first_coeff;
    logic [2:0] quant_pipe;
    wire [7:0] dvalid;
    wire feed = state == APPLY && !issued_all;
    wire consume = state == APPLY && (pass == FWD_ROW ? quant_pipe[2] : dvalid[0]);
    wire accepting = write_valid && write_ready;
    wire last_word = write_col[3:2] == last[3:2];
    wire [4:0] emit_coord = {write_col[3],write_row};

    // Compare signed differences, never absolute pixel values. A constant
    // residual still permits a different prediction at every coordinate.
    wire signed [8:0] residual [0:7];
    logic signed [8:0] residual_q [0:7], first_residual, mean_residual;
    wire [7:0] differs;
    logic compare_valid, mixed;
    wire q80 = round_dc == 37 && round_ac == 43 && quant_dc == 885 &&
               quant_ac == 753 && dequant_dc == 74 && dequant_ac == 87;
    always_ff @(posedge clk) begin
        compare_valid <= !reset && state == LOAD;
        if (state == IDLE) mixed <= 0;
        else if (compare_valid && |differs) mixed <= 1;
        if (state == LOAD && !load_half && load_row == 0) first_residual <= residual[0];
    end
    if (APPROX_DC) begin : average
        // A lane sees at most 32 differences of magnitude 255. Round the
        // signed mean to nearest with exact halves toward positive infinity.
        logic signed [13:0] sums [0:7];
        logic signed [14:0] pairs [0:3];
        logic signed [15:0] halves [0:1];
        logic signed [16:0] total;
        always_ff @(posedge clk) begin
            for (int i=0;i<8;i++) begin
                if (state == IDLE) sums[i] <= 0;
                else if (state == LOAD) sums[i] <= sums[i] + 14'(residual[i]);
            end
            for (int i=0;i<4;i++) pairs[i] <= 15'(sums[2*i]) + 15'(sums[2*i+1]);
            for (int i=0;i<2;i++) halves[i] <= 16'(pairs[2*i]) + 16'(pairs[2*i+1]);
            total <= 17'(halves[0]) + 17'(halves[1]);
            mean_residual <= chroma ? 9'((total + 17'sd32) >>> 6) :
                                      9'((total + 17'sd128) >>> 8);
        end
    end

    // table.py evaluates the pinned butterflies for every signed residual.
    // Address = {chroma,residual[8:0]}, word = {signed level,signed offset}.
    // BEGIN GENERATED Q80 DC ROM
    (* rom_style="distributed" *) logic [19:0] constant_block [0:1023];
    initial begin
        constant_block[0] = 20'h00000;
        constant_block[1] = 20'h00801;
        constant_block[2] = 20'h01002;
        constant_block[3] = 20'h01403;
        constant_block[4] = 20'h01c04;
        constant_block[5] = 20'h02405;
        constant_block[6] = 20'h02806;
        constant_block[7] = 20'h03007;
        constant_block[8] = 20'h03808;
        constant_block[9] = 20'h04009;
        constant_block[10] = 20'h0440a;
        constant_block[11] = 20'h04c0b;
        constant_block[12] = 20'h0540c;
        constant_block[13] = 20'h0580d;
        constant_block[14] = 20'h0600e;
        constant_block[15] = 20'h0680f;
        constant_block[16] = 20'h07010;
        constant_block[17] = 20'h07411;
        constant_block[18] = 20'h07c12;
        constant_block[19] = 20'h08413;
        constant_block[20] = 20'h08c14;
        constant_block[21] = 20'h09015;
        constant_block[22] = 20'h09816;
        constant_block[23] = 20'h0a017;
        constant_block[24] = 20'h0a818;
        constant_block[25] = 20'h0ac19;
        constant_block[26] = 20'h0b41a;
        constant_block[27] = 20'h0bc1b;
        constant_block[28] = 20'h0c01c;
        constant_block[29] = 20'h0c81d;
        constant_block[30] = 20'h0d01e;
        constant_block[31] = 20'h0d81f;
        constant_block[32] = 20'h0dc20;
        constant_block[33] = 20'h0e421;
        constant_block[34] = 20'h0ec22;
        constant_block[35] = 20'h0f023;
        constant_block[36] = 20'h0f824;
        constant_block[37] = 20'h10025;
        constant_block[38] = 20'h10826;
        constant_block[39] = 20'h10c27;
        constant_block[40] = 20'h11428;
        constant_block[41] = 20'h11c29;
        constant_block[42] = 20'h1242a;
        constant_block[43] = 20'h1282b;
        constant_block[44] = 20'h1302c;
        constant_block[45] = 20'h1382d;
        constant_block[46] = 20'h1402e;
        constant_block[47] = 20'h1442f;
        constant_block[48] = 20'h14c30;
        constant_block[49] = 20'h15431;
        constant_block[50] = 20'h15832;
        constant_block[51] = 20'h16033;
        constant_block[52] = 20'h16834;
        constant_block[53] = 20'h17035;
        constant_block[54] = 20'h17436;
        constant_block[55] = 20'h17c37;
        constant_block[56] = 20'h18438;
        constant_block[57] = 20'h18c39;
        constant_block[58] = 20'h1903a;
        constant_block[59] = 20'h1983b;
        constant_block[60] = 20'h1a03c;
        constant_block[61] = 20'h1a43d;
        constant_block[62] = 20'h1ac3e;
        constant_block[63] = 20'h1b43f;
        constant_block[64] = 20'h1bc40;
        constant_block[65] = 20'h1c041;
        constant_block[66] = 20'h1c842;
        constant_block[67] = 20'h1d043;
        constant_block[68] = 20'h1d844;
        constant_block[69] = 20'h1dc45;
        constant_block[70] = 20'h1e446;
        constant_block[71] = 20'h1ec47;
        constant_block[72] = 20'h1f448;
        constant_block[73] = 20'h1f849;
        constant_block[74] = 20'h2004a;
        constant_block[75] = 20'h2084b;
        constant_block[76] = 20'h20c4c;
        constant_block[77] = 20'h2144d;
        constant_block[78] = 20'h21c4e;
        constant_block[79] = 20'h2244f;
        constant_block[80] = 20'h22850;
        constant_block[81] = 20'h23051;
        constant_block[82] = 20'h23852;
        constant_block[83] = 20'h23c53;
        constant_block[84] = 20'h24454;
        constant_block[85] = 20'h24c55;
        constant_block[86] = 20'h25456;
        constant_block[87] = 20'h25857;
        constant_block[88] = 20'h26058;
        constant_block[89] = 20'h26859;
        constant_block[90] = 20'h2705a;
        constant_block[91] = 20'h2745b;
        constant_block[92] = 20'h27c5c;
        constant_block[93] = 20'h2845d;
        constant_block[94] = 20'h28c5e;
        constant_block[95] = 20'h2905f;
        constant_block[96] = 20'h29860;
        constant_block[97] = 20'h2a061;
        constant_block[98] = 20'h2a462;
        constant_block[99] = 20'h2ac63;
        constant_block[100] = 20'h2b464;
        constant_block[101] = 20'h2bc65;
        constant_block[102] = 20'h2c066;
        constant_block[103] = 20'h2c867;
        constant_block[104] = 20'h2d068;
        constant_block[105] = 20'h2d469;
        constant_block[106] = 20'h2dc6a;
        constant_block[107] = 20'h2e46b;
        constant_block[108] = 20'h2ec6c;
        constant_block[109] = 20'h2f06d;
        constant_block[110] = 20'h2f86e;
        constant_block[111] = 20'h3006f;
        constant_block[112] = 20'h30870;
        constant_block[113] = 20'h30c71;
        constant_block[114] = 20'h31472;
        constant_block[115] = 20'h31c73;
        constant_block[116] = 20'h32474;
        constant_block[117] = 20'h32875;
        constant_block[118] = 20'h33076;
        constant_block[119] = 20'h33877;
        constant_block[120] = 20'h33c78;
        constant_block[121] = 20'h34479;
        constant_block[122] = 20'h34c7a;
        constant_block[123] = 20'h3547b;
        constant_block[124] = 20'h3587c;
        constant_block[125] = 20'h3607d;
        constant_block[126] = 20'h3687e;
        constant_block[127] = 20'h3707f;
        constant_block[128] = 20'h37480;
        constant_block[129] = 20'h37c81;
        constant_block[130] = 20'h38482;
        constant_block[131] = 20'h38883;
        constant_block[132] = 20'h39084;
        constant_block[133] = 20'h39885;
        constant_block[134] = 20'h3a086;
        constant_block[135] = 20'h3a487;
        constant_block[136] = 20'h3ac88;
        constant_block[137] = 20'h3b489;
        constant_block[138] = 20'h3bc8a;
        constant_block[139] = 20'h3c08b;
        constant_block[140] = 20'h3c88c;
        constant_block[141] = 20'h3d08d;
        constant_block[142] = 20'h3d48e;
        constant_block[143] = 20'h3dc8f;
        constant_block[144] = 20'h3e490;
        constant_block[145] = 20'h3ec91;
        constant_block[146] = 20'h3f092;
        constant_block[147] = 20'h3f893;
        constant_block[148] = 20'h40094;
        constant_block[149] = 20'h40895;
        constant_block[150] = 20'h40c96;
        constant_block[151] = 20'h41497;
        constant_block[152] = 20'h41c98;
        constant_block[153] = 20'h42099;
        constant_block[154] = 20'h4289a;
        constant_block[155] = 20'h4309b;
        constant_block[156] = 20'h4389c;
        constant_block[157] = 20'h43c9d;
        constant_block[158] = 20'h4449e;
        constant_block[159] = 20'h44c9f;
        constant_block[160] = 20'h454a0;
        constant_block[161] = 20'h458a1;
        constant_block[162] = 20'h460a2;
        constant_block[163] = 20'h468a3;
        constant_block[164] = 20'h470a4;
        constant_block[165] = 20'h474a5;
        constant_block[166] = 20'h47ca6;
        constant_block[167] = 20'h484a7;
        constant_block[168] = 20'h488a8;
        constant_block[169] = 20'h490a9;
        constant_block[170] = 20'h498aa;
        constant_block[171] = 20'h4a0ab;
        constant_block[172] = 20'h4a4ac;
        constant_block[173] = 20'h4acad;
        constant_block[174] = 20'h4b4ae;
        constant_block[175] = 20'h4b8af;
        constant_block[176] = 20'h4c0b0;
        constant_block[177] = 20'h4c8b1;
        constant_block[178] = 20'h4d0b2;
        constant_block[179] = 20'h4d4b3;
        constant_block[180] = 20'h4dcb4;
        constant_block[181] = 20'h4e4b5;
        constant_block[182] = 20'h4ecb6;
        constant_block[183] = 20'h4f0b7;
        constant_block[184] = 20'h4f8b8;
        constant_block[185] = 20'h500b9;
        constant_block[186] = 20'h508ba;
        constant_block[187] = 20'h50cbb;
        constant_block[188] = 20'h514bc;
        constant_block[189] = 20'h51cbd;
        constant_block[190] = 20'h520be;
        constant_block[191] = 20'h528bf;
        constant_block[192] = 20'h530c0;
        constant_block[193] = 20'h538c1;
        constant_block[194] = 20'h53cc2;
        constant_block[195] = 20'h544c3;
        constant_block[196] = 20'h54cc4;
        constant_block[197] = 20'h554c5;
        constant_block[198] = 20'h558c6;
        constant_block[199] = 20'h560c7;
        constant_block[200] = 20'h568c8;
        constant_block[201] = 20'h56cc9;
        constant_block[202] = 20'h574ca;
        constant_block[203] = 20'h57ccb;
        constant_block[204] = 20'h584cc;
        constant_block[205] = 20'h588cd;
        constant_block[206] = 20'h590ce;
        constant_block[207] = 20'h598cf;
        constant_block[208] = 20'h5a0d0;
        constant_block[209] = 20'h5a4d1;
        constant_block[210] = 20'h5acd2;
        constant_block[211] = 20'h5b4d3;
        constant_block[212] = 20'h5b8d4;
        constant_block[213] = 20'h5c0d5;
        constant_block[214] = 20'h5c8d6;
        constant_block[215] = 20'h5d0d7;
        constant_block[216] = 20'h5d4d8;
        constant_block[217] = 20'h5dcd9;
        constant_block[218] = 20'h5e4da;
        constant_block[219] = 20'h5ecdb;
        constant_block[220] = 20'h5f0dc;
        constant_block[221] = 20'h5f8dd;
        constant_block[222] = 20'h600de;
        constant_block[223] = 20'h604df;
        constant_block[224] = 20'h60ce0;
        constant_block[225] = 20'h614e1;
        constant_block[226] = 20'h61ce2;
        constant_block[227] = 20'h620e3;
        constant_block[228] = 20'h628e4;
        constant_block[229] = 20'h630e5;
        constant_block[230] = 20'h634e6;
        constant_block[231] = 20'h63ce7;
        constant_block[232] = 20'h644e8;
        constant_block[233] = 20'h64ce9;
        constant_block[234] = 20'h654ea;
        constant_block[235] = 20'h658eb;
        constant_block[236] = 20'h660ec;
        constant_block[237] = 20'h668ed;
        constant_block[238] = 20'h66cee;
        constant_block[239] = 20'h674ef;
        constant_block[240] = 20'h67cf0;
        constant_block[241] = 20'h684f1;
        constant_block[242] = 20'h688f2;
        constant_block[243] = 20'h690f3;
        constant_block[244] = 20'h698f4;
        constant_block[245] = 20'h69cf5;
        constant_block[246] = 20'h6a4f6;
        constant_block[247] = 20'h6acf7;
        constant_block[248] = 20'h6b4f8;
        constant_block[249] = 20'h6b8f9;
        constant_block[250] = 20'h6c0fa;
        constant_block[251] = 20'h6c8fb;
        constant_block[252] = 20'h6d0fc;
        constant_block[253] = 20'h6d4fd;
        constant_block[254] = 20'h6dcfe;
        constant_block[255] = 20'h6e4ff;
        constant_block[256] = 20'h00000;
        constant_block[257] = 20'h91f01;
        constant_block[258] = 20'h92702;
        constant_block[259] = 20'h92f03;
        constant_block[260] = 20'h93304;
        constant_block[261] = 20'h93b05;
        constant_block[262] = 20'h94306;
        constant_block[263] = 20'h94b08;
        constant_block[264] = 20'h94f08;
        constant_block[265] = 20'h95709;
        constant_block[266] = 20'h95f0a;
        constant_block[267] = 20'h9670c;
        constant_block[268] = 20'h96b0c;
        constant_block[269] = 20'h9730d;
        constant_block[270] = 20'h97b0e;
        constant_block[271] = 20'h97f0f;
        constant_block[272] = 20'h98710;
        constant_block[273] = 20'h98f11;
        constant_block[274] = 20'h99712;
        constant_block[275] = 20'h99b13;
        constant_block[276] = 20'h9a314;
        constant_block[277] = 20'h9ab15;
        constant_block[278] = 20'h9b317;
        constant_block[279] = 20'h9b717;
        constant_block[280] = 20'h9bf18;
        constant_block[281] = 20'h9c719;
        constant_block[282] = 20'h9cf1b;
        constant_block[283] = 20'h9d31b;
        constant_block[284] = 20'h9db1c;
        constant_block[285] = 20'h9e31d;
        constant_block[286] = 20'h9e71e;
        constant_block[287] = 20'h9ef1f;
        constant_block[288] = 20'h9f720;
        constant_block[289] = 20'h9ff21;
        constant_block[290] = 20'ha0322;
        constant_block[291] = 20'ha0b23;
        constant_block[292] = 20'ha1324;
        constant_block[293] = 20'ha1725;
        constant_block[294] = 20'ha1f26;
        constant_block[295] = 20'ha2727;
        constant_block[296] = 20'ha2f28;
        constant_block[297] = 20'ha3329;
        constant_block[298] = 20'ha3b2a;
        constant_block[299] = 20'ha432b;
        constant_block[300] = 20'ha4b2c;
        constant_block[301] = 20'ha4f2d;
        constant_block[302] = 20'ha572e;
        constant_block[303] = 20'ha5f2f;
        constant_block[304] = 20'ha6731;
        constant_block[305] = 20'ha6b31;
        constant_block[306] = 20'ha7332;
        constant_block[307] = 20'ha7b33;
        constant_block[308] = 20'ha7f34;
        constant_block[309] = 20'ha8735;
        constant_block[310] = 20'ha8f36;
        constant_block[311] = 20'ha9737;
        constant_block[312] = 20'ha9b38;
        constant_block[313] = 20'haa339;
        constant_block[314] = 20'haab3a;
        constant_block[315] = 20'haaf3b;
        constant_block[316] = 20'hab73c;
        constant_block[317] = 20'habf3d;
        constant_block[318] = 20'hac73e;
        constant_block[319] = 20'hacb3f;
        constant_block[320] = 20'had340;
        constant_block[321] = 20'hadb41;
        constant_block[322] = 20'hae342;
        constant_block[323] = 20'hae743;
        constant_block[324] = 20'haef44;
        constant_block[325] = 20'haf745;
        constant_block[326] = 20'haff46;
        constant_block[327] = 20'hb0347;
        constant_block[328] = 20'hb0b48;
        constant_block[329] = 20'hb1349;
        constant_block[330] = 20'hb174a;
        constant_block[331] = 20'hb1f4b;
        constant_block[332] = 20'hb274c;
        constant_block[333] = 20'hb2f4d;
        constant_block[334] = 20'hb334e;
        constant_block[335] = 20'hb3b4f;
        constant_block[336] = 20'hb4350;
        constant_block[337] = 20'hb4b51;
        constant_block[338] = 20'hb4f52;
        constant_block[339] = 20'hb5753;
        constant_block[340] = 20'hb5f54;
        constant_block[341] = 20'hb6355;
        constant_block[342] = 20'hb6b56;
        constant_block[343] = 20'hb7357;
        constant_block[344] = 20'hb7b58;
        constant_block[345] = 20'hb7f59;
        constant_block[346] = 20'hb875a;
        constant_block[347] = 20'hb8f5b;
        constant_block[348] = 20'hb975c;
        constant_block[349] = 20'hb9b5d;
        constant_block[350] = 20'hba35e;
        constant_block[351] = 20'hbab5f;
        constant_block[352] = 20'hbaf60;
        constant_block[353] = 20'hbb761;
        constant_block[354] = 20'hbbf62;
        constant_block[355] = 20'hbc763;
        constant_block[356] = 20'hbcb64;
        constant_block[357] = 20'hbd365;
        constant_block[358] = 20'hbdb66;
        constant_block[359] = 20'hbe367;
        constant_block[360] = 20'hbe768;
        constant_block[361] = 20'hbef69;
        constant_block[362] = 20'hbf76a;
        constant_block[363] = 20'hbfb6b;
        constant_block[364] = 20'hc036c;
        constant_block[365] = 20'hc0b6d;
        constant_block[366] = 20'hc136e;
        constant_block[367] = 20'hc176f;
        constant_block[368] = 20'hc1f70;
        constant_block[369] = 20'hc2771;
        constant_block[370] = 20'hc2f72;
        constant_block[371] = 20'hc3373;
        constant_block[372] = 20'hc3b74;
        constant_block[373] = 20'hc4375;
        constant_block[374] = 20'hc4b76;
        constant_block[375] = 20'hc4f77;
        constant_block[376] = 20'hc5778;
        constant_block[377] = 20'hc5f79;
        constant_block[378] = 20'hc637a;
        constant_block[379] = 20'hc6b7b;
        constant_block[380] = 20'hc737c;
        constant_block[381] = 20'hc7b7d;
        constant_block[382] = 20'hc7f7e;
        constant_block[383] = 20'hc877f;
        constant_block[384] = 20'hc8f80;
        constant_block[385] = 20'hc9381;
        constant_block[386] = 20'hc9b82;
        constant_block[387] = 20'hca383;
        constant_block[388] = 20'hcab84;
        constant_block[389] = 20'hcaf85;
        constant_block[390] = 20'hcb786;
        constant_block[391] = 20'hcbf87;
        constant_block[392] = 20'hcc788;
        constant_block[393] = 20'hccb89;
        constant_block[394] = 20'hcd38a;
        constant_block[395] = 20'hcdb8b;
        constant_block[396] = 20'hce38c;
        constant_block[397] = 20'hce78d;
        constant_block[398] = 20'hcef8e;
        constant_block[399] = 20'hcf78f;
        constant_block[400] = 20'hcfb90;
        constant_block[401] = 20'hd0391;
        constant_block[402] = 20'hd0b92;
        constant_block[403] = 20'hd1393;
        constant_block[404] = 20'hd1794;
        constant_block[405] = 20'hd1f95;
        constant_block[406] = 20'hd2796;
        constant_block[407] = 20'hd2f97;
        constant_block[408] = 20'hd3398;
        constant_block[409] = 20'hd3b99;
        constant_block[410] = 20'hd439a;
        constant_block[411] = 20'hd479b;
        constant_block[412] = 20'hd4f9c;
        constant_block[413] = 20'hd579d;
        constant_block[414] = 20'hd5f9e;
        constant_block[415] = 20'hd639f;
        constant_block[416] = 20'hd6ba0;
        constant_block[417] = 20'hd73a1;
        constant_block[418] = 20'hd7ba2;
        constant_block[419] = 20'hd7fa3;
        constant_block[420] = 20'hd87a4;
        constant_block[421] = 20'hd8fa5;
        constant_block[422] = 20'hd93a6;
        constant_block[423] = 20'hd9ba7;
        constant_block[424] = 20'hda3a8;
        constant_block[425] = 20'hdaba9;
        constant_block[426] = 20'hdafaa;
        constant_block[427] = 20'hdb7ab;
        constant_block[428] = 20'hdbfac;
        constant_block[429] = 20'hdc7ad;
        constant_block[430] = 20'hdcbae;
        constant_block[431] = 20'hdd3af;
        constant_block[432] = 20'hddbb0;
        constant_block[433] = 20'hddfb1;
        constant_block[434] = 20'hde7b2;
        constant_block[435] = 20'hdefb3;
        constant_block[436] = 20'hdf7b4;
        constant_block[437] = 20'hdfbb5;
        constant_block[438] = 20'he03b6;
        constant_block[439] = 20'he0bb7;
        constant_block[440] = 20'he0fb8;
        constant_block[441] = 20'he17b9;
        constant_block[442] = 20'he1fba;
        constant_block[443] = 20'he27bb;
        constant_block[444] = 20'he2fbc;
        constant_block[445] = 20'he33bd;
        constant_block[446] = 20'he3bbe;
        constant_block[447] = 20'he43bf;
        constant_block[448] = 20'he47c0;
        constant_block[449] = 20'he4fc1;
        constant_block[450] = 20'he57c2;
        constant_block[451] = 20'he5fc3;
        constant_block[452] = 20'he63c4;
        constant_block[453] = 20'he6bc5;
        constant_block[454] = 20'he73c6;
        constant_block[455] = 20'he77c7;
        constant_block[456] = 20'he7fc8;
        constant_block[457] = 20'he87c9;
        constant_block[458] = 20'he8fca;
        constant_block[459] = 20'he93cb;
        constant_block[460] = 20'he9bcc;
        constant_block[461] = 20'hea3cd;
        constant_block[462] = 20'heabce;
        constant_block[463] = 20'heafcf;
        constant_block[464] = 20'heb7d0;
        constant_block[465] = 20'hebfd1;
        constant_block[466] = 20'hec7d2;
        constant_block[467] = 20'hecbd3;
        constant_block[468] = 20'hed3d4;
        constant_block[469] = 20'hedbd5;
        constant_block[470] = 20'hedfd6;
        constant_block[471] = 20'hee7d7;
        constant_block[472] = 20'heefd8;
        constant_block[473] = 20'hef7d9;
        constant_block[474] = 20'hefbda;
        constant_block[475] = 20'hf03db;
        constant_block[476] = 20'hf0bdc;
        constant_block[477] = 20'hf13dd;
        constant_block[478] = 20'hf17de;
        constant_block[479] = 20'hf1fdf;
        constant_block[480] = 20'hf27e0;
        constant_block[481] = 20'hf2be1;
        constant_block[482] = 20'hf33e2;
        constant_block[483] = 20'hf3be3;
        constant_block[484] = 20'hf43e4;
        constant_block[485] = 20'hf47e5;
        constant_block[486] = 20'hf4fe6;
        constant_block[487] = 20'hf57e7;
        constant_block[488] = 20'hf5fe8;
        constant_block[489] = 20'hf63e9;
        constant_block[490] = 20'hf6bea;
        constant_block[491] = 20'hf73eb;
        constant_block[492] = 20'hf77ec;
        constant_block[493] = 20'hf7fed;
        constant_block[494] = 20'hf87ee;
        constant_block[495] = 20'hf8fef;
        constant_block[496] = 20'hf93f0;
        constant_block[497] = 20'hf9bf1;
        constant_block[498] = 20'hfa3f2;
        constant_block[499] = 20'hfabf3;
        constant_block[500] = 20'hfaff4;
        constant_block[501] = 20'hfb7f5;
        constant_block[502] = 20'hfbff6;
        constant_block[503] = 20'hfc3f7;
        constant_block[504] = 20'hfcbf8;
        constant_block[505] = 20'hfd3f9;
        constant_block[506] = 20'hfdbfa;
        constant_block[507] = 20'hfdffb;
        constant_block[508] = 20'hfe7fc;
        constant_block[509] = 20'hfeffd;
        constant_block[510] = 20'hff3fe;
        constant_block[511] = 20'hffbff;
        constant_block[512] = 20'h00000;
        constant_block[513] = 20'h00401;
        constant_block[514] = 20'h00802;
        constant_block[515] = 20'h00c04;
        constant_block[516] = 20'h01005;
        constant_block[517] = 20'h01005;
        constant_block[518] = 20'h01406;
        constant_block[519] = 20'h01807;
        constant_block[520] = 20'h01c08;
        constant_block[521] = 20'h02009;
        constant_block[522] = 20'h0240a;
        constant_block[523] = 20'h0280c;
        constant_block[524] = 20'h0280c;
        constant_block[525] = 20'h02c0d;
        constant_block[526] = 20'h0300e;
        constant_block[527] = 20'h0340f;
        constant_block[528] = 20'h03810;
        constant_block[529] = 20'h03c11;
        constant_block[530] = 20'h04013;
        constant_block[531] = 20'h04013;
        constant_block[532] = 20'h04414;
        constant_block[533] = 20'h04815;
        constant_block[534] = 20'h04c16;
        constant_block[535] = 20'h05017;
        constant_block[536] = 20'h05418;
        constant_block[537] = 20'h05819;
        constant_block[538] = 20'h05819;
        constant_block[539] = 20'h05c1b;
        constant_block[540] = 20'h0601c;
        constant_block[541] = 20'h0641d;
        constant_block[542] = 20'h0681e;
        constant_block[543] = 20'h06c1f;
        constant_block[544] = 20'h07020;
        constant_block[545] = 20'h07422;
        constant_block[546] = 20'h07422;
        constant_block[547] = 20'h07823;
        constant_block[548] = 20'h07c24;
        constant_block[549] = 20'h08025;
        constant_block[550] = 20'h08426;
        constant_block[551] = 20'h08827;
        constant_block[552] = 20'h08c29;
        constant_block[553] = 20'h08c29;
        constant_block[554] = 20'h0902a;
        constant_block[555] = 20'h0942b;
        constant_block[556] = 20'h0982c;
        constant_block[557] = 20'h09c2d;
        constant_block[558] = 20'h0a02e;
        constant_block[559] = 20'h0a42f;
        constant_block[560] = 20'h0a42f;
        constant_block[561] = 20'h0a831;
        constant_block[562] = 20'h0ac32;
        constant_block[563] = 20'h0b033;
        constant_block[564] = 20'h0b434;
        constant_block[565] = 20'h0b835;
        constant_block[566] = 20'h0bc36;
        constant_block[567] = 20'h0c038;
        constant_block[568] = 20'h0c038;
        constant_block[569] = 20'h0c439;
        constant_block[570] = 20'h0c83a;
        constant_block[571] = 20'h0cc3b;
        constant_block[572] = 20'h0d03c;
        constant_block[573] = 20'h0d43d;
        constant_block[574] = 20'h0d83e;
        constant_block[575] = 20'h0d83e;
        constant_block[576] = 20'h0dc40;
        constant_block[577] = 20'h0e041;
        constant_block[578] = 20'h0e442;
        constant_block[579] = 20'h0e843;
        constant_block[580] = 20'h0ec44;
        constant_block[581] = 20'h0f045;
        constant_block[582] = 20'h0f447;
        constant_block[583] = 20'h0f447;
        constant_block[584] = 20'h0f848;
        constant_block[585] = 20'h0fc49;
        constant_block[586] = 20'h1004a;
        constant_block[587] = 20'h1044b;
        constant_block[588] = 20'h1084c;
        constant_block[589] = 20'h10c4d;
        constant_block[590] = 20'h10c4d;
        constant_block[591] = 20'h1104f;
        constant_block[592] = 20'h11450;
        constant_block[593] = 20'h11851;
        constant_block[594] = 20'h11c52;
        constant_block[595] = 20'h12053;
        constant_block[596] = 20'h12454;
        constant_block[597] = 20'h12454;
        constant_block[598] = 20'h12856;
        constant_block[599] = 20'h12c57;
        constant_block[600] = 20'h13058;
        constant_block[601] = 20'h13459;
        constant_block[602] = 20'h1385a;
        constant_block[603] = 20'h13c5b;
        constant_block[604] = 20'h1405d;
        constant_block[605] = 20'h1405d;
        constant_block[606] = 20'h1445e;
        constant_block[607] = 20'h1485f;
        constant_block[608] = 20'h14c60;
        constant_block[609] = 20'h15061;
        constant_block[610] = 20'h15462;
        constant_block[611] = 20'h15863;
        constant_block[612] = 20'h15863;
        constant_block[613] = 20'h15c65;
        constant_block[614] = 20'h16066;
        constant_block[615] = 20'h16467;
        constant_block[616] = 20'h16868;
        constant_block[617] = 20'h16c69;
        constant_block[618] = 20'h1706a;
        constant_block[619] = 20'h1746c;
        constant_block[620] = 20'h1746c;
        constant_block[621] = 20'h1786d;
        constant_block[622] = 20'h17c6e;
        constant_block[623] = 20'h1806f;
        constant_block[624] = 20'h18470;
        constant_block[625] = 20'h18871;
        constant_block[626] = 20'h18c72;
        constant_block[627] = 20'h18c72;
        constant_block[628] = 20'h19074;
        constant_block[629] = 20'h19475;
        constant_block[630] = 20'h19876;
        constant_block[631] = 20'h19c77;
        constant_block[632] = 20'h1a078;
        constant_block[633] = 20'h1a479;
        constant_block[634] = 20'h1a87b;
        constant_block[635] = 20'h1a87b;
        constant_block[636] = 20'h1ac7c;
        constant_block[637] = 20'h1b07d;
        constant_block[638] = 20'h1b47e;
        constant_block[639] = 20'h1b87f;
        constant_block[640] = 20'h1bc80;
        constant_block[641] = 20'h1c082;
        constant_block[642] = 20'h1c082;
        constant_block[643] = 20'h1c483;
        constant_block[644] = 20'h1c884;
        constant_block[645] = 20'h1cc85;
        constant_block[646] = 20'h1d086;
        constant_block[647] = 20'h1d487;
        constant_block[648] = 20'h1d888;
        constant_block[649] = 20'h1d888;
        constant_block[650] = 20'h1dc8a;
        constant_block[651] = 20'h1e08b;
        constant_block[652] = 20'h1e48c;
        constant_block[653] = 20'h1e88d;
        constant_block[654] = 20'h1ec8e;
        constant_block[655] = 20'h1f08f;
        constant_block[656] = 20'h1f491;
        constant_block[657] = 20'h1f491;
        constant_block[658] = 20'h1f892;
        constant_block[659] = 20'h1fc93;
        constant_block[660] = 20'h20094;
        constant_block[661] = 20'h20495;
        constant_block[662] = 20'h20896;
        constant_block[663] = 20'h20c97;
        constant_block[664] = 20'h20c97;
        constant_block[665] = 20'h21099;
        constant_block[666] = 20'h2149a;
        constant_block[667] = 20'h2189b;
        constant_block[668] = 20'h21c9c;
        constant_block[669] = 20'h2209d;
        constant_block[670] = 20'h2249e;
        constant_block[671] = 20'h2249e;
        constant_block[672] = 20'h228a0;
        constant_block[673] = 20'h22ca1;
        constant_block[674] = 20'h230a2;
        constant_block[675] = 20'h234a3;
        constant_block[676] = 20'h238a4;
        constant_block[677] = 20'h23ca5;
        constant_block[678] = 20'h23ca5;
        constant_block[679] = 20'h240a6;
        constant_block[680] = 20'h244a8;
        constant_block[681] = 20'h248a9;
        constant_block[682] = 20'h24caa;
        constant_block[683] = 20'h250ab;
        constant_block[684] = 20'h254ac;
        constant_block[685] = 20'h258ad;
        constant_block[686] = 20'h258ad;
        constant_block[687] = 20'h25caf;
        constant_block[688] = 20'h260b0;
        constant_block[689] = 20'h264b1;
        constant_block[690] = 20'h268b2;
        constant_block[691] = 20'h26cb3;
        constant_block[692] = 20'h270b4;
        constant_block[693] = 20'h270b4;
        constant_block[694] = 20'h274b6;
        constant_block[695] = 20'h278b7;
        constant_block[696] = 20'h27cb8;
        constant_block[697] = 20'h280b9;
        constant_block[698] = 20'h284ba;
        constant_block[699] = 20'h288bb;
        constant_block[700] = 20'h288bb;
        constant_block[701] = 20'h28cbc;
        constant_block[702] = 20'h290be;
        constant_block[703] = 20'h294bf;
        constant_block[704] = 20'h298c0;
        constant_block[705] = 20'h29cc1;
        constant_block[706] = 20'h2a0c2;
        constant_block[707] = 20'h2a4c3;
        constant_block[708] = 20'h2a4c3;
        constant_block[709] = 20'h2a8c5;
        constant_block[710] = 20'h2acc6;
        constant_block[711] = 20'h2b0c7;
        constant_block[712] = 20'h2b4c8;
        constant_block[713] = 20'h2b8c9;
        constant_block[714] = 20'h2bcca;
        constant_block[715] = 20'h2bcca;
        constant_block[716] = 20'h2c0cb;
        constant_block[717] = 20'h2c4cd;
        constant_block[718] = 20'h2c8ce;
        constant_block[719] = 20'h2cccf;
        constant_block[720] = 20'h2d0d0;
        constant_block[721] = 20'h2d4d1;
        constant_block[722] = 20'h2d8d2;
        constant_block[723] = 20'h2d8d2;
        constant_block[724] = 20'h2dcd4;
        constant_block[725] = 20'h2e0d5;
        constant_block[726] = 20'h2e4d6;
        constant_block[727] = 20'h2e8d7;
        constant_block[728] = 20'h2ecd8;
        constant_block[729] = 20'h2f0d9;
        constant_block[730] = 20'h2f0d9;
        constant_block[731] = 20'h2f4db;
        constant_block[732] = 20'h2f8dc;
        constant_block[733] = 20'h2fcdd;
        constant_block[734] = 20'h300de;
        constant_block[735] = 20'h304df;
        constant_block[736] = 20'h308e0;
        constant_block[737] = 20'h308e0;
        constant_block[738] = 20'h30ce1;
        constant_block[739] = 20'h310e3;
        constant_block[740] = 20'h314e4;
        constant_block[741] = 20'h318e5;
        constant_block[742] = 20'h31ce6;
        constant_block[743] = 20'h320e7;
        constant_block[744] = 20'h324e8;
        constant_block[745] = 20'h324e8;
        constant_block[746] = 20'h328ea;
        constant_block[747] = 20'h32ceb;
        constant_block[748] = 20'h330ec;
        constant_block[749] = 20'h334ed;
        constant_block[750] = 20'h338ee;
        constant_block[751] = 20'h33cef;
        constant_block[752] = 20'h33cef;
        constant_block[753] = 20'h340f1;
        constant_block[754] = 20'h344f2;
        constant_block[755] = 20'h348f3;
        constant_block[756] = 20'h34cf4;
        constant_block[757] = 20'h350f5;
        constant_block[758] = 20'h354f6;
        constant_block[759] = 20'h358f7;
        constant_block[760] = 20'h358f7;
        constant_block[761] = 20'h35cf9;
        constant_block[762] = 20'h360fa;
        constant_block[763] = 20'h364fb;
        constant_block[764] = 20'h368fc;
        constant_block[765] = 20'h36cfd;
        constant_block[766] = 20'h370fe;
        constant_block[767] = 20'h370fe;
        constant_block[768] = 20'h00000;
        constant_block[769] = 20'hc9302;
        constant_block[770] = 20'hc9302;
        constant_block[771] = 20'hc9703;
        constant_block[772] = 20'hc9b04;
        constant_block[773] = 20'hc9f05;
        constant_block[774] = 20'hca306;
        constant_block[775] = 20'hca708;
        constant_block[776] = 20'hcab09;
        constant_block[777] = 20'hcaf0a;
        constant_block[778] = 20'hcaf0a;
        constant_block[779] = 20'hcb30b;
        constant_block[780] = 20'hcb70c;
        constant_block[781] = 20'hcbb0d;
        constant_block[782] = 20'hcbf0e;
        constant_block[783] = 20'hcc310;
        constant_block[784] = 20'hcc711;
        constant_block[785] = 20'hcc711;
        constant_block[786] = 20'hccb12;
        constant_block[787] = 20'hccf13;
        constant_block[788] = 20'hcd314;
        constant_block[789] = 20'hcd715;
        constant_block[790] = 20'hcdb17;
        constant_block[791] = 20'hcdf18;
        constant_block[792] = 20'hcdf18;
        constant_block[793] = 20'hce319;
        constant_block[794] = 20'hce71a;
        constant_block[795] = 20'hceb1b;
        constant_block[796] = 20'hcef1c;
        constant_block[797] = 20'hcf31d;
        constant_block[798] = 20'hcf71f;
        constant_block[799] = 20'hcfb20;
        constant_block[800] = 20'hcfb20;
        constant_block[801] = 20'hcff21;
        constant_block[802] = 20'hd0322;
        constant_block[803] = 20'hd0723;
        constant_block[804] = 20'hd0b24;
        constant_block[805] = 20'hd0f26;
        constant_block[806] = 20'hd1327;
        constant_block[807] = 20'hd1327;
        constant_block[808] = 20'hd1728;
        constant_block[809] = 20'hd1b29;
        constant_block[810] = 20'hd1f2a;
        constant_block[811] = 20'hd232b;
        constant_block[812] = 20'hd272c;
        constant_block[813] = 20'hd2b2e;
        constant_block[814] = 20'hd2b2e;
        constant_block[815] = 20'hd2f2f;
        constant_block[816] = 20'hd3330;
        constant_block[817] = 20'hd3731;
        constant_block[818] = 20'hd3b32;
        constant_block[819] = 20'hd3f33;
        constant_block[820] = 20'hd4335;
        constant_block[821] = 20'hd4736;
        constant_block[822] = 20'hd4736;
        constant_block[823] = 20'hd4b37;
        constant_block[824] = 20'hd4f38;
        constant_block[825] = 20'hd5339;
        constant_block[826] = 20'hd573a;
        constant_block[827] = 20'hd5b3c;
        constant_block[828] = 20'hd5f3d;
        constant_block[829] = 20'hd5f3d;
        constant_block[830] = 20'hd633e;
        constant_block[831] = 20'hd673f;
        constant_block[832] = 20'hd6b40;
        constant_block[833] = 20'hd6f41;
        constant_block[834] = 20'hd7342;
        constant_block[835] = 20'hd7744;
        constant_block[836] = 20'hd7b45;
        constant_block[837] = 20'hd7b45;
        constant_block[838] = 20'hd7f46;
        constant_block[839] = 20'hd8347;
        constant_block[840] = 20'hd8748;
        constant_block[841] = 20'hd8b49;
        constant_block[842] = 20'hd8f4b;
        constant_block[843] = 20'hd934c;
        constant_block[844] = 20'hd934c;
        constant_block[845] = 20'hd974d;
        constant_block[846] = 20'hd9b4e;
        constant_block[847] = 20'hd9f4f;
        constant_block[848] = 20'hda350;
        constant_block[849] = 20'hda751;
        constant_block[850] = 20'hdab53;
        constant_block[851] = 20'hdab53;
        constant_block[852] = 20'hdaf54;
        constant_block[853] = 20'hdb355;
        constant_block[854] = 20'hdb756;
        constant_block[855] = 20'hdbb57;
        constant_block[856] = 20'hdbf58;
        constant_block[857] = 20'hdc35a;
        constant_block[858] = 20'hdc75b;
        constant_block[859] = 20'hdc75b;
        constant_block[860] = 20'hdcb5c;
        constant_block[861] = 20'hdcf5d;
        constant_block[862] = 20'hdd35e;
        constant_block[863] = 20'hdd75f;
        constant_block[864] = 20'hddb61;
        constant_block[865] = 20'hddf62;
        constant_block[866] = 20'hddf62;
        constant_block[867] = 20'hde363;
        constant_block[868] = 20'hde764;
        constant_block[869] = 20'hdeb65;
        constant_block[870] = 20'hdef66;
        constant_block[871] = 20'hdf367;
        constant_block[872] = 20'hdf769;
        constant_block[873] = 20'hdfb6a;
        constant_block[874] = 20'hdfb6a;
        constant_block[875] = 20'hdff6b;
        constant_block[876] = 20'he036c;
        constant_block[877] = 20'he076d;
        constant_block[878] = 20'he0b6e;
        constant_block[879] = 20'he0f70;
        constant_block[880] = 20'he1371;
        constant_block[881] = 20'he1371;
        constant_block[882] = 20'he1772;
        constant_block[883] = 20'he1b73;
        constant_block[884] = 20'he1f74;
        constant_block[885] = 20'he2375;
        constant_block[886] = 20'he2776;
        constant_block[887] = 20'he2b78;
        constant_block[888] = 20'he2b78;
        constant_block[889] = 20'he2f79;
        constant_block[890] = 20'he337a;
        constant_block[891] = 20'he377b;
        constant_block[892] = 20'he3b7c;
        constant_block[893] = 20'he3f7d;
        constant_block[894] = 20'he437f;
        constant_block[895] = 20'he4780;
        constant_block[896] = 20'he4780;
        constant_block[897] = 20'he4b81;
        constant_block[898] = 20'he4f82;
        constant_block[899] = 20'he5383;
        constant_block[900] = 20'he5784;
        constant_block[901] = 20'he5b85;
        constant_block[902] = 20'he5f87;
        constant_block[903] = 20'he5f87;
        constant_block[904] = 20'he6388;
        constant_block[905] = 20'he6789;
        constant_block[906] = 20'he6b8a;
        constant_block[907] = 20'he6f8b;
        constant_block[908] = 20'he738c;
        constant_block[909] = 20'he778e;
        constant_block[910] = 20'he778e;
        constant_block[911] = 20'he7b8f;
        constant_block[912] = 20'he7f90;
        constant_block[913] = 20'he8391;
        constant_block[914] = 20'he8792;
        constant_block[915] = 20'he8b93;
        constant_block[916] = 20'he8f95;
        constant_block[917] = 20'he9396;
        constant_block[918] = 20'he9396;
        constant_block[919] = 20'he9797;
        constant_block[920] = 20'he9b98;
        constant_block[921] = 20'he9f99;
        constant_block[922] = 20'hea39a;
        constant_block[923] = 20'hea79b;
        constant_block[924] = 20'heab9d;
        constant_block[925] = 20'heab9d;
        constant_block[926] = 20'heaf9e;
        constant_block[927] = 20'heb39f;
        constant_block[928] = 20'heb7a0;
        constant_block[929] = 20'hebba1;
        constant_block[930] = 20'hebfa2;
        constant_block[931] = 20'hec3a4;
        constant_block[932] = 20'hec3a4;
        constant_block[933] = 20'hec7a5;
        constant_block[934] = 20'hecba6;
        constant_block[935] = 20'hecfa7;
        constant_block[936] = 20'hed3a8;
        constant_block[937] = 20'hed7a9;
        constant_block[938] = 20'hedbaa;
        constant_block[939] = 20'hedfac;
        constant_block[940] = 20'hedfac;
        constant_block[941] = 20'hee3ad;
        constant_block[942] = 20'hee7ae;
        constant_block[943] = 20'heebaf;
        constant_block[944] = 20'heefb0;
        constant_block[945] = 20'hef3b1;
        constant_block[946] = 20'hef7b3;
        constant_block[947] = 20'hef7b3;
        constant_block[948] = 20'hefbb4;
        constant_block[949] = 20'heffb5;
        constant_block[950] = 20'hf03b6;
        constant_block[951] = 20'hf07b7;
        constant_block[952] = 20'hf0bb8;
        constant_block[953] = 20'hf0fba;
        constant_block[954] = 20'hf0fba;
        constant_block[955] = 20'hf13bb;
        constant_block[956] = 20'hf17bc;
        constant_block[957] = 20'hf1bbd;
        constant_block[958] = 20'hf1fbe;
        constant_block[959] = 20'hf23bf;
        constant_block[960] = 20'hf27c0;
        constant_block[961] = 20'hf2bc2;
        constant_block[962] = 20'hf2bc2;
        constant_block[963] = 20'hf2fc3;
        constant_block[964] = 20'hf33c4;
        constant_block[965] = 20'hf37c5;
        constant_block[966] = 20'hf3bc6;
        constant_block[967] = 20'hf3fc7;
        constant_block[968] = 20'hf43c9;
        constant_block[969] = 20'hf43c9;
        constant_block[970] = 20'hf47ca;
        constant_block[971] = 20'hf4bcb;
        constant_block[972] = 20'hf4fcc;
        constant_block[973] = 20'hf53cd;
        constant_block[974] = 20'hf57ce;
        constant_block[975] = 20'hf5bd0;
        constant_block[976] = 20'hf5fd1;
        constant_block[977] = 20'hf5fd1;
        constant_block[978] = 20'hf63d2;
        constant_block[979] = 20'hf67d3;
        constant_block[980] = 20'hf6bd4;
        constant_block[981] = 20'hf6fd5;
        constant_block[982] = 20'hf73d6;
        constant_block[983] = 20'hf77d8;
        constant_block[984] = 20'hf77d8;
        constant_block[985] = 20'hf7bd9;
        constant_block[986] = 20'hf7fda;
        constant_block[987] = 20'hf83db;
        constant_block[988] = 20'hf87dc;
        constant_block[989] = 20'hf8bdd;
        constant_block[990] = 20'hf8fdf;
        constant_block[991] = 20'hf93e0;
        constant_block[992] = 20'hf93e0;
        constant_block[993] = 20'hf97e1;
        constant_block[994] = 20'hf9be2;
        constant_block[995] = 20'hf9fe3;
        constant_block[996] = 20'hfa3e4;
        constant_block[997] = 20'hfa7e5;
        constant_block[998] = 20'hfabe7;
        constant_block[999] = 20'hfabe7;
        constant_block[1000] = 20'hfafe8;
        constant_block[1001] = 20'hfb3e9;
        constant_block[1002] = 20'hfb7ea;
        constant_block[1003] = 20'hfbbeb;
        constant_block[1004] = 20'hfbfec;
        constant_block[1005] = 20'hfc3ee;
        constant_block[1006] = 20'hfc3ee;
        constant_block[1007] = 20'hfc7ef;
        constant_block[1008] = 20'hfcbf0;
        constant_block[1009] = 20'hfcff1;
        constant_block[1010] = 20'hfd3f2;
        constant_block[1011] = 20'hfd7f3;
        constant_block[1012] = 20'hfdbf4;
        constant_block[1013] = 20'hfdff6;
        constant_block[1014] = 20'hfdff6;
        constant_block[1015] = 20'hfe3f7;
        constant_block[1016] = 20'hfe7f8;
        constant_block[1017] = 20'hfebf9;
        constant_block[1018] = 20'hfeffa;
        constant_block[1019] = 20'hff3fb;
        constant_block[1020] = 20'hff7fd;
        constant_block[1021] = 20'hff7fd;
        constant_block[1022] = 20'hffbfe;
        constant_block[1023] = 20'hfffff;
    end
    // END GENERATED Q80 DC ROM
    logic signed [9:0] dc_level, dc_offset;
    wire [8:0] table_idx = APPROX_DC ? mean_residual : first_residual;
    always_ff @(posedge clk) {dc_level,dc_offset} <= constant_block[{chroma,table_idx}];
    wire signed [17:0] dc_inverse = {{4{dc_offset[9]}},dc_offset,4'b0};
    // Start one full group ahead. Staging eight pixels per clock stays
    // ahead of the four-pixel output even when there are no stalls.
    logic filling;
    logic [4:0] fill_count;
    wire dc_fill = state == PRIME || filling;
    wire [4:0] fill_index = chroma ? fill_count : {fill_count[0],fill_count[4:1]};
    wire [4:0] result_index = dc_fill ? fill_index : retire;
    always_ff @(posedge clk) begin
        if (reset || state == IDLE) begin
            filling <= 0;
            fill_count <= 0;
        end else if (dc_fill) begin
            filling <= fill_count != final_index;
            fill_count <= fill_count + 1'b1;
        end
    end

    // A 32-slot plane uses {vector_group,sample}. After a transpose the
    // group and sample high bits exchange places. Bank = row[2:0] XOR col[2:0].
    // A complete read burst (32 or 8 clocks) retires before the first result
    // (DCT latency 120 or 72). Thus a single pipelined XOR permutation can
    // serve both reads and writes, with no overlapping memory generations.
    logic [4:0] slot [0:3];
    logic [3:0] from_mem, to_mem;
    always_ff @(posedge clk) begin
        if (reset) begin
            from_mem <= 0;
            to_mem <= 0;
            quant_pipe <= 0;
        end else begin
            from_mem <= {from_mem[2:0],feed};
            to_mem <= {to_mem[2:0],consume};
            quant_pipe <= {quant_pipe[1:0],state == APPLY && pass == FWD_ROW && dvalid[0]};
        end
        slot[0] <= feed ? issue : retire;
        for (int i=1;i<4;i++) slot[i] <= slot[i-1];
    end
    wire finish_pass = to_mem[3] && slot[3] == final_index;
    wire store_dq = consume && pass == FWD_ROW;
    wire store_levels = from_mem[3] && pass == INV_ROW;
    wire [4:0] natural_write = state == LOAD ? {load_half,load_row} :
                               store_levels ? slot[3] : result_index;
    wire [4:0] natural_read = state == EMIT ? emit_coord : issue;
    wire [4:0] predictor_index = {load_half,load_row};
    wire direct_input = pass == FWD_COL || pass == INV_ROW;
    logic signed [15:0] route [0:7], permute_lo [0:7], transposed [0:7];
    wire [63:0] eight_pixels;

    function automatic logic signed [15:0] clip16(input logic signed [17:0] v);
        if (v[17:15] != {3{v[15]}}) clip16 = v[17] ? 16'sh8000 : 16'sh7fff;
        else clip16 = v[15:0];
    endfunction

    function automatic [7:0] pixel(input logic signed [17:0] v, input logic [7:0] p);
        logic signed [18:0] y;
        y = ((19'(v)+19'sd8) >>> 4) + $signed({11'd0,p});
        pixel = y[18] ? 8'd0 : |y[17:8] ? 8'd255 : y[7:0];
    endfunction

    for (genvar b=0; b<8; b++) begin : bank
        localparam logic [2:0] LANE = 3'(b);
        (* ram_style="distributed" *) logic signed [15:0] natural [0:31];
        (* ram_style="distributed" *) logic signed [15:0] diagonal [0:31];
        (* ram_style="distributed" *) logic [7:0] predictors [0:31];
        (* ram_style="distributed" *) logic [7:0] reconstructed [0:31];
        logic signed [15:0] direct_q [0:3];
        logic signed [15:0] bank_read, write_data;
        wire [4:0] bank_index = {issue[3],issue[4],LANE ^ issue[2:0]};
        wire [2:0] lo = LANE ^ {1'b0,slot[1][1:0]};
        wire [2:0] hi = LANE ^ {slot[2][2],2'b0};
        wire signed [15:0] din = direct_input ? direct_q[3] : transposed[b];
        wire signed [17:0] dout, level, dequant;
        wire dc = first_coeff && (b == 0);
        su65_dct dct(.clk, .reset, .is16(!chroma), .inverse(pass[1]),
            .cos12(pass == FWD_ROW && !chroma), .in_valid(from_mem[3]),
            .sample_in({{2{din[15]}},din}), .in_ready(),
            .out_valid(dvalid[b]), .sample_out(dout));
        quant_lane quantize(clk, dc, dout, round_dc, round_ac, quant_dc, quant_ac,
                            dequant_dc, dequant_ac, level, dequant);

        wire [7:0] p = pred[b*8+:8];
        wire signed [15:0] difference = $signed({8'd0,src[b*8+:8]}) - $signed({8'd0,p});
        assign residual[b] = difference[8:0];
        assign differs[b] = residual_q[b] != first_residual;
        always_ff @(posedge clk) if (state == LOAD) residual_q[b] <= residual[b];
        wire signed [18:0] wide = 19'(dout);
        wire signed [17:0] rounded = chroma ? 18'((wide+19'sd1) >>> 1) :
                                              18'((wide+19'sd2) >>> 2);
        // FWD_COL operates on 8-bit pixel differences scaled by four. Its
        // rounded result fits in signed 16 bits. INV_ROW clips before INV_COL.
        wire signed [15:0] transformed = pass == INV_ROW ? clip16(rounded) : rounded[15:0];
        wire signed [15:0] constant_level = b == 0 && fill_count == 0 ? 16'(dc_level) : 16'sd0;
        wire signed [15:0] next_natural = dc_fill ? constant_level :
                                           state == LOAD ? difference <<< 2 :
                                           store_levels ? transposed[b] : clip16(dequant);
        wire signed [15:0] direct = natural[natural_read];
        wire [17:0] extended = {{2{direct[15]}},direct};
        always_ff @(posedge clk) begin
            if (state == LOAD) predictors[predictor_index] <= p;
            // Residuals -> dequantized levels -> reordered quantized levels.
            // INV_ROW overwrites each dequantized entry only after reading it.
            if (state == LOAD || store_dq || store_levels || dc_fill)
                natural[natural_write] <= next_natural;
            direct_q[0] <= direct;
            for (int j=1;j<4;j++) direct_q[j] <= direct_q[j-1];

            bank_read <= diagonal[bank_index];
            write_data <= pass == FWD_ROW ? level[15:0] : transformed;
            route[b] <= to_mem[0] ? write_data : bank_read;
            permute_lo[b] <= route[lo];
            transposed[b] <= permute_lo[hi];
            if (to_mem[3] && pass != INV_COL)
                diagonal[slot[3]] <= transposed[b];
            if (dc_fill || (consume && pass == INV_COL))
                reconstructed[result_index] <= pixel(dc_fill ? dc_inverse : dout,predictors[result_index]);

            if (accepting && !write_col[3]) level_values[18*b+:18] <= extended;
            if (accepting && (write_col[3] || chroma))
                level_values[144+18*b+:18] <= chroma ? 18'd0 : extended;
        end
        assign eight_pixels[8*b+:8] = reconstructed[emit_coord];
    end

    assign start_ready = !reset && state == IDLE;
    assign read_valid = !reset && state == REQUEST;
    assign response_ready = !reset && state == RESPONSE;
    assign write_valid = !reset && state == EMIT;
    assign write_word = write_col[2] ? eight_pixels[63:32] : eight_pixels[31:0];
    assign level_valid = !reset && state == LEVEL;
    assign result_valid = !reset && state == RESULT;

    logic [8:0] pair0, pair1;
    logic add_bottom;
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            pass <= FWD_COL;
            add_bottom <= 0;
        end else begin
            // Accumulate only accepted edge pixels. The final row's LEVEL
            // handshake provides the extra cycle to commit the final sum.
            add_bottom <= accepting && write_row == last;
            pair0 <= {1'b0,write_word[7:0]} + {1'b0,write_word[15:8]};
            pair1 <= {1'b0,write_word[23:16]} + {1'b0,write_word[31:24]};
            if (add_bottom) bottom_sum <= bottom_sum + 12'(pair0) + 12'(pair1);
            if (accepting && last_word) right_sum <= right_sum + 12'(write_word[31:24]);
            case (state)
                IDLE: if (start_valid) begin
                    read_address <= source_address;
                    load_row <= 0;
                    load_half <= 0;
                    bottom_sum <= 0;
                    right_sum <= 0;
                    result_good <= 0;
                    pass <= FWD_COL;
                    first_coeff <= 1;
                    issue <= 0;
                    retire <= 0;
                    issued_all <= 0;
                    state <= REQUEST;
                end
                REQUEST: if (read_ready) state <= RESPONSE;
                RESPONSE: if (response_valid) begin
                    src <= response_source_pixels;
                    pred <= inter ? response_reference_pixels : {16{dc_pixel}};
                    state <= response_error ? RESULT : LOAD;
                end
                LOAD: begin
                    src[63:0] <= src[127:64];
                    pred[63:0] <= pred[127:64];
                    load_half <= !load_half && !chroma;
                    if (chroma || load_half) begin
                        load_row <= load_row+1'b1;
                        read_address <= read_address + (chroma ? 64'd1024 : 64'd2048);
                        state <= load_row == last ? CHECK_LAST : REQUEST;
                    end
                end
                CHECK_LAST: state <= DECIDE;
                DECIDE: begin
                    if (!q80 || (!APPROX_DC && mixed)) state <= APPLY;
                    else if (APPROX_DC) state <= SUM;
                    else state <= PRIME;
                end
                SUM: state <= MEAN;
                MEAN: state <= LOOKUP;
                LOOKUP: state <= PRIME;
                PRIME: begin
                    write_row <= 0;
                    write_col <= 0;
                    state <= EMIT;
                end
                APPLY: begin
                    if (feed) begin
                        if (issue == final_index) issued_all <= 1;
                        issue <= issue + 1'b1;
                    end
                    if (dvalid[0] && pass == FWD_ROW) first_coeff <= 0;
                    if (consume) retire <= retire+1'b1;
                    if (finish_pass) begin
                        pass <= pass + 1'b1;
                        issued_all <= 0;
                        issue <= 0;
                        retire <= 0;
                        if (pass == INV_COL) begin
                            write_row <= 0;
                            write_col <= 0;
                            state <= EMIT;
                        end
                    end
                end
                EMIT: if (accepting) begin
                    write_col <= write_col+4'd4;
                    if (last_word) state <= LEVEL;
                end
                LEVEL: if (level_ready) begin
                    write_col <= 0;
                    write_row <= write_row + 1'b1;
                    if (write_row == last) begin
                        result_good <= 1;
                        state <= RESULT;
                    end else state <= EMIT;
                end
                RESULT: if (result_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
