`timescale 1ns/1ps
// The reference uses the original parallel transform and scalar quantizers
// on complete blocks, independent of both the new ROM and serial DCT.
module dc_test #(parameter integer N=16, parameter bit APPROX=0);
    localparam integer AW=$clog2(N);
    logic clk=0, reset=1, start_valid=0, result_ready=0, inter, stall;
    always #2.5 clk=~clk;
    wire chroma=N==8;
    logic [7:0] dc_pixel;
    logic [2047:0] source, prediction, golden_source;
    wire [4:0] bad_row=31;
    wire start_ready, result_valid, result_good;
    wire [11:0] bottom_sum, right_sum;
    exercise #(.FAST(1),.APPROX(APPROX)) actual(.*);

    integer issued, pixels, levels;
    wire ref_ready, q_valid, out_valid;
    wire [AW-1:0] q_row, out_column;
    wire [N*18-1:0] q_levels;
    wire [N*8-1:0] reconstructed_column;
    logic [N*8-1:0] gold_pixel[0:N-1];
    logic [N*18-1:0] gold_level[0:N-1];
    recon_plane #(.N(N)) original(
        .clk, .reset, .in_valid(issued<N), .in_ready(ref_ready),
        .source_row(golden_source[issued*128+:8*N]),
        .prediction_row(prediction[issued*128+:8*N]),
        .round_dc(15'd37), .round_ac(15'd43), .quant_dc(15'd885),
        .quant_ac(15'd753), .dequant_dc(15'd74), .dequant_ac(15'd87),
        .q_valid,.q_row,.q_levels,.out_valid,.out_column,.reconstructed_column
    );
    always @(posedge clk) begin
        if (reset) begin
            issued <= N;
            levels <= 0;
            pixels <= 0;
        end else if (start_valid) begin
            issued <= 0;
            levels <= 0;
            pixels <= 0;
        end else begin
            if (ref_ready && issued<N) issued <= issued+1;
            if (q_valid) begin
                gold_level[q_row] <= q_levels;
                levels <= levels+1;
            end
            if (out_valid) begin
                gold_pixel[out_column] <= reconstructed_column;
                pixels <= pixels+1;
            end
        end
    end

    integer seed=511681;
    integer nom_cycles, fallback_cycles, trials=0;
    task automatic trial(input integer value, input bit mixed);
        integer k, p, d, mean, t, bottom, right_total, total;
        begin
            source={256{8'h0f}};
            prediction={256{8'hfe}};
            golden_source=0;
            inter=APPROX || value%5!=0;
            stall=!mixed && value%13==7;
            dc_pixel=value<0 ? 8'(-value) : 0;
            total=0;
            for (int r=0;r<N;r++) for (int c=0;c<N;c++) begin
                k=(r*16+c)*8;
                d=value;
                p=dc_pixel;
                if (APPROX) begin
                    p=64+($random(seed)&127);
                    if (value==0 || value==1) d=(r<N/2) ? 0 : (value==0 ? -1 : 1);
                    else d=($random(seed)&127)-64;
                end else if (inter) begin
                    // Keep both operands in range while varying the predictor.
                    if (value<0) p=-value+(($random(seed)&255)%(256+value));
                    else p=($random(seed)&255)%(256-value);
                end
                if (mixed && r==N-1 && c==N-1) d=d+17;
                prediction[k+:8]=8'(p);
                source[k+:8]=8'(p+d);
                total=total+d;
            end
            golden_source=source;
            if (APPROX) begin
                mean=(total+N*N/2) >>> (2*AW);
                for (int r=0;r<N;r++) for (int c=0;c<N;c++) begin
                    k=(r*16+c)*8;
                    golden_source[k+:8] = 8'(32'(prediction[k+:8])+mean);
                end
            end
            if (!start_ready) $fatal(1,"worker busy");
            start_valid=1;
            @(negedge clk);
            start_valid=0;
            t=0;
            while ((!result_valid || pixels!=N || levels!=N) && t<3000) begin
                @(negedge clk);
                t=t+1;
            end
            if (t>=3000 || !result_good) $fatal(1,"timeout v=%0d",value);
            if (mixed) begin
                fallback_cycles=actual.cycles;
                if (actual.cycles < 350) $fatal(1,"failed to detect last-pixel difference");
            end else if (!stall) begin
                nom_cycles=actual.cycles;
                if (actual.cycles >= (chroma ? 100 : 215)) $fatal(1,"DC path skipped v=%0d",value);
            end
            bottom=0;
            right_total=0;
            for (int r=0;r<N;r++) begin
                if (gold_level[r]!==actual.levels[r][18*N-1:0])
                    $fatal(1,"N=%0d v=%0d row=%0d levels got=%h want=%h",N,value,r,
                           actual.levels[r][18*N-1:0],gold_level[r]);
                for (int c=0;c<N;c++) begin
                    if (gold_pixel[c][8*r+:8]!==actual.words[(N*r+c)/4][8*(c%4)+:8])
                        $fatal(1,"N=%0d v=%0d r=%0d c=%0d pixel got=%d want=%d",N,value,r,c,
                               actual.words[(N*r+c)/4][8*(c%4)+:8],gold_pixel[c][8*r+:8]);
                    if (r==N-1) bottom=bottom+32'(gold_pixel[c][8*r+:8]);
                    if (c==N-1) right_total=right_total+32'(gold_pixel[c][8*r+:8]);
                end
            end
            if (bottom_sum!==12'(bottom) || right_sum!==12'(right_total)) $fatal(1,"bad edge sum");
            result_ready=1;
            @(negedge clk);
            result_ready=0;
            trials=trials+1;
        end
    endtask
    integer count=511;
    initial begin
        if ($value$plusargs("count=%d",count)) $display("count=%0d",count);
        repeat(3) @(negedge clk);
        reset=0;
        @(negedge clk);
        fallback_cycles=0;
        for (int i=0;i<count;i++) trial(APPROX ? i : i-255,0);
        if (!APPROX) trial(0,1);
        $display("PASS width=%0d approximate=%0d dc_blocks=%0d trials=%0d nominal_cycles=%0d fallback_cycles=%0d",
                 N,APPROX,count,trials,nom_cycles,fallback_cycles);
        $finish;
    end
endmodule
