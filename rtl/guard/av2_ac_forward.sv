`timescale 1ns/1ps
// 16x16 luma DCT_DCT, with full precision between passes. Input is the
// original Y block minus the reconstructed reference. A spatially constant predictor has zero AC contribution.
// Supply 16 rows, one per PAIRS clocks or slower, then wait for done && take.
// N counts DC, which the predictor derives separately from ysum.
module av2_ac_forward #(
    parameter int N = 55
) (
    input wire [5:0] scan13,
    output logic [18:0] coeff13,
    input logic [11:0] quant_step,
    input logic [18:0] reciprocal,
    input logic clk, reset,
    input logic row_valid,
    input logic [127:0] row_data, reference,
    output logic done,
    output logic [593:0] amplitudes,
    input logic take,
    output logic signed [16:0] ysum,
    output logic [(N-1)*8-1:0] ac
);
    localparam int PAIRS = N == 36 ? 4 : 5;
    localparam logic [3:0] LAST = 4'(2*PAIRS-1);
    if (N != 36 && N != 55) begin : illegal_scan
        initial $error("N must be 36 or 55");
    end

    // Dct_Kernel16, AV2 v1.0.0. Tap 0 in the low byte, followed by 1..7.
    // The second half reverses the first and changes sign for odd frequencies.
    function automatic logic [63:0] kernel(input logic [3:0] freq);
        case (freq)
            4'd0: kernel = 64'h4040404040404040;
            4'd1: kernel = 64'h091a2b394650575a;
            4'd2: kernel = 64'ha7b5ceee12324b59;
            4'd3: kernel = 64'he6baa6b0d5093957;
            4'd4: kernel = 64'h5323ddadaddd2353;
            4'd5: kernel = 64'h2b5a39e6a9ba0950;
            4'd6: kernel = 64'hb5125932cea7ee4b;
            4'd7: kernel = 64'hc7b01a5a09a9d546;
            4'd8: kernel = 64'h40c0c04040c0c040;
            4'd9: kernel = 64'h462ba9f75ae6b039;
            default: kernel = 0;
        endcase
    endfunction

    // Produce two adjacent horizontal frequencies per clock. The maximum
    // absolute partial sum is bounded by 255*1024, which fits signed 19.
    logic [2:0] pair_no;
    logic [3:0] next_row, hrow;
    logic issuing;
    logic [3:0] h_valid;
    logic [6:0] h_tag [0:3];
    always_ff @(posedge clk) begin
        if (reset) begin
            next_row <= 0;
            issuing <= 0;
            h_valid <= 0;
        end else begin
            if (row_valid) begin
                next_row <= next_row + 1'b1;
                hrow <= next_row;
                pair_no <= 0;
                issuing <= 1;
            end else if (issuing) begin
                pair_no <= pair_no + 1'b1;
                issuing <= pair_no != 3'(PAIRS-1);
            end
            h_valid <= {h_valid[2:0], issuing};
        end
        h_tag[0] <= {hrow,pair_no};
        for (int i=1; i<4; i++) h_tag[i] <= h_tag[i-1];
    end

    logic signed [18:0] h_result [0:1];
    for (genvar odd=0; odd<2; odd++) begin : horizontal
        wire [63:0] coeffs = kernel({pair_no,odd[0]});
        logic signed [9:0] sample [0:7];
        (* use_dsp = "yes" *) logic signed [17:0] prod [0:7];
        logic signed [18:0] sum2 [0:3], sum4 [0:1];
        for (genvar i=0; i<8; i++) begin : taps
            wire signed [9:0] a = {2'b0,row_data[i*8+:8]} - {2'b0,reference[i*8+:8]};
            wire signed [9:0] b = {2'b0,row_data[(15-i)*8+:8]} - {2'b0,reference[(15-i)*8+:8]};
            always_ff @(posedge clk) begin
                if (row_valid) sample[i] <= odd ? a-b : a+b;
                prod[i] <= sample[i] * $signed(coeffs[i*8+:8]);
            end
        end
        always_ff @(posedge clk) begin
            for (int j=0; j<4; j++) sum2[j] <= prod[2*j] + prod[2*j+1];
            for (int j=0; j<2; j++) sum4[j] <= sum2[2*j] + sum2[2*j+1];
            h_result[odd] <= sum4[0] + sum4[1];
        end
    end

    // Transpose the row products between the two transform passes.
    // Frequency zero is 64 times a row sum, exact even for all-white input.
    wire [3:0] wrow = h_tag[3][6:3];
    wire [2:0] wpair = h_tag[3][2:0];
    logic [3:0] u, v, diagonal;
    logic running;
    wire final_issue = u == LAST && v == 0;
    logic [8:0] pipe_valid, pipe_last;
    always_ff @(posedge clk) begin
        if (reset) begin
            running <= 0;
            pipe_valid <= 0;
        end else begin
            pipe_valid <= {pipe_valid[7:0],running};
            if (h_valid[3] && wrow == 15 && wpair == 3'(PAIRS-1)) begin
                // Scan (v,u) = (1,0), (0,1), (2,0), (1,1), ...
                running <= 1;
                diagonal <= 1;
                u <= 0;
                v <= 1;
            end else if (running) begin
                if (final_issue) running <= 0;
                else if (v == 0) begin
                    diagonal <= diagonal + 1'b1;
                    u <= 0;
                    v <= diagonal + 1'b1;
                end else begin
                    u <= u + 1'b1;
                    v <= v - 1'b1;
                end
            end
        end
        pipe_last <= {pipe_last[7:0],final_issue};
        if (h_valid[3] && wpair == 0)
            ysum <= (wrow == 0 ? 17'sd0 : ysum) + 17'($signed(h_result[0][18:6]));
    end

    logic signed [18:0] column [0:15];

    logic odd_col;
    always_ff @(posedge clk) odd_col <= u[0];
    for (genvar y=0; y<16; y++) begin : transpose
        (* ram_style = "distributed" *) logic [37:0] rows [0:7];
        logic [37:0] both;
        always_ff @(posedge clk) begin
            if (h_valid[3] && wrow == y)
                rows[wpair] <= {h_result[1],h_result[0]};
            both <= rows[u[3:1]];
            column[y] <= odd_col ? both[37:19] : both[18:0];
        end
    end


    // Vertical pass, one diagonal-scan coefficient each clock.
    logic [3:0] freq;
    logic odd_row;
    logic [63:0] k1, k2;
    logic signed [19:0] folded [0:7];
    (* use_dsp = "yes" *) logic signed [27:0] vp [0:7];
    logic signed [28:0] vs2 [0:3], vs4 [0:1], transformed;
    always_ff @(posedge clk) begin
        freq <= v;
        k1 <= kernel(freq);              // 1
        odd_row <= freq[0];
        k2 <= k1;                        // 2
        for (int i=0; i<8; i++) begin
            folded[i] <= odd_row ? column[i]-column[15-i] : column[i]+column[15-i];
            vp[i] <= folded[i] * $signed(k2[i*8+:8]); // 3
        end
        for (int j=0; j<4; j++) vs2[j] <= vp[2*j] + vp[2*j+1];   // 4
        for (int j=0; j<2; j++) vs4[j] <= vs2[2*j] + vs2[2*j+1]; // 5
        transformed <= vs4[0] + vs4[1];                           // 6
    end

    // Q176, step = 784*8192. Round half away from zero. The unsigned
    // reciprocal 2675/2^17 is exact after truncation for 0..6223 because
    // 2675*49 = 2^17 + 3, and 6223*3 < 2^17. Beyond 6223 we saturate.
    wire [28:0] magnitude = transformed[28] ? -transformed : transformed;
    logic [12:0] rounded;
    wire [31:0] product = rounded * reciprocal;
    (* use_dsp = "yes" *) logic [10:0] quotient;
    logic neg1, neg2;
    logic [10:0] m1,m2;
    wire [7:0] level = |quotient[10:7] ? 8'd127 : {1'b0,quotient[6:0]};
    wire [7:0] signed_level = neg2 ? -level : level;
    // Capture the completed page at take, while the next DCT can fill the other.
    // The RDO DC step (scan13 == 0) prefetches the first AC for the next tick.
    (* syn_ramstyle="block_ram" *) logic [18:0] buffer13[0:127];
    logic [5:0] position13;
    logic fill13,read13;
    always_ff @(posedge clk)begin
        if(reset)begin
            position13<=0;
            fill13<=0;
            read13<=0;
        end else begin
            if(pipe_valid[8])begin
                position13<=pipe_last[8] ? 0 : position13+1'b1;
                if(pipe_last[8])fill13<=!fill13;
            end
            if(take)read13<=!fill13;
        end
        if(pipe_valid[8] && !reset)buffer13[{fill13,position13}]<={m2,signed_level};
        coeff13<=buffer13[{read13,scan13}];
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && pipe_valid[8])
        assert(pipe_last[8]==(position13==53));
`endif
    always_ff @(posedge clk) begin
        rounded <= 13'(magnitude>>16)+13'(quant_step[11:4]);   // 7
        neg1 <= transformed[28];
        m1 <= magnitude[27:17]; m2 <= m1;
        if (pipe_valid[8]) amplitudes <= {m2,amplitudes[593:11]};
        quotient <= 11'(product[31:24]);    // 8
        neg2 <= neg1;
        if (pipe_valid[8]) ac <= {signed_level,ac[(N-1)*8-1:8]}; // 9
        if (reset) done <= 0;
        else if (pipe_valid[8] && pipe_last[8]) done <= 1;
        else if (take) done <= 0;
    end
endmodule
