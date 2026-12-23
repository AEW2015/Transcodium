`timescale 1ns/1ps
module su65_shared_transforms (
    input logic clk, reset,
    input logic [3:0] coarse,
    input logic [3:0] f_request, f_row,
    output logic [3:0] f_ready,
    input logic signed [17:0] f_data [0:3][0:15],
    output logic [3:0] f_out,
    output wire signed [17:0] f_result [0:15],
    input logic [3:0] i_request,
    output logic [3:0] i_ready,
    input logic signed [17:0] i_data [0:3][0:15],
    output logic [3:0] i_out,
    output wire signed [17:0] i_result [0:15],
    input logic [8:0] q_cutoff [0:3][0:7],
    input logic [3:0] q_dc,
    output logic [3:0] q_out,
    output wire signed [17:0] q_level [0:7], q_dequant [0:7]
);
    logic [1:0] f_select, i_select;
    logic [3:0] f_grant, i_grant;

    function automatic logic [1:0] choose(input logic [3:0] requests, input logic [1:0] first);
        if (requests[first]) return first;
        if (requests[2'(first + 2'd1)]) return first + 2'd1;
        if (requests[2'(first + 2'd2)]) return first + 2'd2;
        return first + 2'd3;
    endfunction

    // Grant a requester for the next cycle. Recheck its request at issue
    // so a grant left over from a completed pass cannot issue a vector.
    wire [1:0] f_first = f_select + 2'd1;
    wire [1:0] i_first = i_select + 2'd1;
    wire [1:0] f_choice = choose(f_request, f_first);
    wire [1:0] i_choice = choose(i_request, i_first);
    assign f_ready = f_grant & {4{!reset}};
    assign i_ready = i_grant & {4{!reset}};
    wire f_accept = |(f_ready & f_request);
    wire i_accept = |(i_ready & i_request);

    logic f_valid_in, i_valid_in, f_row_in;
    logic [1:0] f_owner_in, i_owner_in;
    logic signed [17:0] f_samples [0:15], i_samples [0:15];
    logic [1:0] f_tag [0:11], i_tag [0:11];
    logic [11:0] f_pass;
    logic [1:0] q_tag [0:2];
    logic [2:0] q_valid;
    wire f_valid_out, i_valid_out;
    wire signed [17:0] i_prepared [0:15];
    wire [1:0] f_owner = f_tag[11];

    // Each worker issues in order and preallocates its scratch and level
    // arrays. It consumes every addressed return, even while issue stalls.
    always_ff @(posedge clk) begin
        if (reset) begin
            f_select <= 3;
            i_select <= 3;
            f_grant <= 0;
            i_grant <= 0;
            f_valid_in <= 0;
            i_valid_in <= 0;
            q_valid <= 0;
        end else begin
            f_select <= f_choice;
            i_select <= i_choice;
            f_grant <= 4'b0001 << f_choice;
            i_grant <= 4'b0001 << i_choice;
            f_valid_in <= f_accept;
            i_valid_in <= i_accept;
            q_valid <= {q_valid[1:0], f_valid_out && f_pass[11]};
        end
        f_owner_in <= f_select;
        i_owner_in <= i_select;
        f_row_in <= f_row[f_select];
        for (int lane=0; lane<16; lane++) begin
            f_samples[lane] <= (f_data[0][lane] & {18{f_grant[0]}}) |
                               (f_data[1][lane] & {18{f_grant[1]}}) |
                               (f_data[2][lane] & {18{f_grant[2]}}) |
                               (f_data[3][lane] & {18{f_grant[3]}});
            i_samples[lane] <= (i_data[0][lane] & {18{i_grant[0]}}) |
                               (i_data[1][lane] & {18{i_grant[1]}}) |
                               (i_data[2][lane] & {18{i_grant[2]}}) |
                               (i_data[3][lane] & {18{i_grant[3]}});
        end
        f_tag[0] <= f_owner_in;
        i_tag[0] <= i_owner_in;
        f_pass <= {f_pass[10:0], f_row_in};
        for (int stage=1; stage<12; stage++) begin
            f_tag[stage] <= f_tag[stage-1];
            i_tag[stage] <= i_tag[stage-1];
        end
        q_tag[0] <= f_owner;
        q_tag[1] <= q_tag[0];
        q_tag[2] <= q_tag[1];
    end

    assign f_out = f_valid_out ? (4'b0001 << f_owner) : 4'b0;
    assign i_out = i_valid_out ? (4'b0001 << i_tag[11]) : 4'b0;
    assign q_out = q_valid[2] ? (4'b0001 << q_tag[2]) : 4'b0;

    su65_shared_fdct forward_dct(clk, reset, f_valid_in, f_row_in, f_samples, f_valid_out, f_result);
    av1_idct16_pipe inverse_dct(clk, reset, i_valid_in, 1'b1, i_prepared, i_valid_out, i_result);
    wire [1:0] fq = coarse[f_owner] ? 2'd3 : f_owner==2'd3 ? 2'd1 : f_owner;
    wire [1:0] iq = coarse[i_owner_in] ? 2'd3 : i_owner_in==2'd3 ? 2'd1 : i_owner_in;
    wire [14:0] round_dc = fq == 2'd0 ? 15'd43 : fq == 2'd1 ? 15'd61 : fq == 2'd2 ? 15'd55 : 15'd111;
    wire [14:0] round_ac = fq == 2'd0 ? 15'd52 : fq == 2'd1 ? 15'd76 : fq == 2'd2 ? 15'd68 : 15'd152;
    wire [14:0] quant_dc = fq == 2'd0 ? 15'd753 : fq == 2'd1 ? 15'd532 : fq == 2'd2 ? 15'd590 : 15'd293;
    wire [14:0] quant_ac = fq == 2'd0 ? 15'd630 : fq == 2'd1 ? 15'd431 : fq == 2'd2 ? 15'd481 : 15'd214;
    wire [14:0] dc_step = fq == 2'd0 ? 15'd87 : fq == 2'd1 ? 15'd123 : fq == 2'd2 ? 15'd111 : 15'd223;
    wire [14:0] ac_step = fq == 2'd0 ? 15'd104 : fq == 2'd1 ? 15'd152 : fq == 2'd2 ? 15'd136 : 15'd305;
    for (genvar lane=0; lane<8; lane++) begin : quantizers
        // One constant dequantizer per shared lane. IDCT stage 1 only
        // reorders and captures these operands.
        wire signed [17:0] level = i_samples[lane];
        wire signed [17:0] idc = iq==0 ? 18'sd87 : iq==1 ? 18'sd123 : iq==2 ? 18'sd111 : 18'sd223;
        wire signed [17:0] iac = iq==0 ? 18'sd104 : iq==1 ? 18'sd152 : iq==2 ? 18'sd136 : 18'sd305;
        (* use_dsp="yes" *) wire signed [17:0] restored = level * (lane==0 && i_samples[8][0] ? idc : iac);
        wire signed [17:0] clipped = restored[16:15] == {2{restored[17]}} ?
            18'($signed(restored[15:0])) : (restored[17] ? -18'sd32768 : 18'sd32767);
        assign i_prepared[lane] = i_samples[8][1] ? clipped : i_samples[lane];
        assign i_prepared[8+lane] = 0;
        wire dc = lane == 0 && q_dc[f_owner];
        quant_lane quantize(clk, dc, q_cutoff[f_owner][lane], f_result[lane],
                            round_dc, round_ac, quant_dc, quant_ac, dc_step, ac_step,
                            q_level[lane], q_dequant[lane]);
    end
endmodule
