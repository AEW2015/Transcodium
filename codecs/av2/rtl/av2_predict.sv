`timescale 1ns/1ps
// Q80, 8-bit, DCT_DCT with only DC, no loop filters. For every signed
// sample difference the reconstructed key block equals its source mean.
// This permits forwarding means directly to the edge and anchor stores.
// A partial key invalidates the anchor. The caller forces a key after abort.
module av2_predict #(
    parameter int DEADZONE = 2
) (
    input logic clk, reset, key, block_valid,
    output logic block_ready,
    input logic [23:0] means,
    output logic levels_valid,
    input logic levels_ready,
    output logic [32:0] levels,
    output logic changed
);
    wire advance = !levels_valid || levels_ready;
    assign block_ready = !reset && advance;
    wire take = block_valid && block_ready;
    logic [12:0] ordinal;
    logic [4:0] sb_x;
    wire [3:0] sub = ordinal[3:0];
    wire [6:0] x = {sb_x,sub[2],sub[0]};
    wire [1:0] y = {sub[3],sub[1]};
    logic first_sb_row;

    // Raster SB64s with Morton order inside an SB. Only the current
    // four west positions and one north edge for each column are live.
    (* ram_style = "distributed" *) logic [23:0] north [0:127];
    (* ram_style = "distributed" *) logic [23:0] west [0:3];
    (* ram_style = "block" *) logic [23:0] anchor [0:8191];
    logic [23:0] above, left, reference, source;
    logic have_top, have_left, intra;
    always_ff @(posedge clk) begin
        if (take) begin
            if (key) begin
                north[x] <= means;
                west[y] <= means;
                anchor[ordinal] <= means;
            end else begin
                reference <= anchor[ordinal];
            end
            above <= north[x];
            left <= west[y];
            source <= means;
            have_top <= !first_sb_row || y != 0;
            have_left <= x != 0;
            intra <= key;
        end
    end

    logic [3:0] valid;
    always_ff @(posedge clk) begin
        if (reset) begin
            ordinal <= 0;
            sb_x <= 0;
            first_sb_row <= 1;
            valid <= 0;
            levels_valid <= 0;
        end else if (advance) begin
            valid <= {valid[2:0],take};
            levels_valid <= valid[3];
            if (take) begin
                ordinal <= ordinal + 1'b1;
                if (&sub) begin
                    sb_x <= sb_x == 29 ? 0 : sb_x + 1'b1;
                    if (sb_x == 29) first_sb_row <= 0;
                end
            end
        end
    end

    logic intra_q, intra_d, change_q;
    for (genvar p=0; p<3; p++) begin : plane
        wire [7:0] a = above[8*p+:8];
        wire [7:0] b = left[8*p+:8];
        wire [7:0] avg = 8'(({1'b0,a} + {1'b0,b} + 9'd1) >> 1);
        logic [7:0] pred, sample;
        logic signed [8:0] delta;
        wire [7:0] magnitude = delta[8] ? -delta[7:0] : delta[7:0];
        logic [19:0] scaled;
        logic negative;
        wire [10:0] quantized = 11'(scaled >> (p == 0 ? 10 : 11));
        if (p == 0) begin : report
            always_ff @(posedge clk) if (advance) begin
                intra_q <= intra;
                intra_d <= intra_q;
                change_q <= magnitude >= 6;
                changed <= change_q;
            end
        end
        always_ff @(posedge clk) if (advance) begin
            pred <= !intra ? reference[8*p+:8] :
                    have_top && have_left ? avg :
                    have_top ? a : have_left ? b : 8'd128;
            sample <= source[8*p+:8];
            delta <= $signed({1'b0,sample}) - $signed({1'b0,pred});
            // Equivalent to round(abs(delta)*(128 or 64)/49) for 0..255.
            // See verify/test_dc.py for the exhaustive integer check.
            scaled <= !intra_d && int'(magnitude) <= DEADZONE ? 20'd0 :
                      magnitude * 12'd2675 + (p == 0 ? 20'd501 : 20'd1002);
            negative <= delta[8];
            levels[11*p+:11] <= negative ? -quantized : quantized;
        end
    end
endmodule
