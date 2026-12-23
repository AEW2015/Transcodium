`timescale 1ns/1ps
// Standalone 8-bit AV1 luma CDEF kernel, damping 5. A controller supplies
// 12 columns (12 rows, top at bit zero, bit 8 of each sample marks invalid)
// including a two-sample halo. It handles skipped blocks separately.
// Output order is row-major. No memory, DMA or frame interface is implied.
module cdef8 (
    input logic clk,reset,start,
    output logic ready,
    input logic [3:0] level,
    input logic [2:0] secondary,
    input logic col_valid,
    output logic col_ready,
    input logic [107:0] col,
    output logic valid,
    input logic take,
    output logic [7:0] pixel,
    output logic [5:0] index,
    output logic [2:0] direction,
    output logic [3:0] adjusted
);
    typedef enum logic [3:0] {IDLE,LOAD,PROJECT,ENERGY,SELECT_DIR,VARIANCE,
        SCALE,STRENGTH,FILTER,DRAIN} state_t;
    state_t phase;
    wire step=!valid || take;
    assign ready=!reset && phase==IDLE;
    assign col_ready=!reset && phase==LOAD;

    logic [3:0] strength;
    logic [2:0] sec;
    logic [5:0] serial;
    wire [2:0] cx=serial[2:0],cy=serial[5:3];
    logic [8:0] patch [0:11][0:11];
    // The same central 5x5 window is used for every pixel. Rotate one sample
    // per tick. Restore the input patch after the projection phase.
    for(genvar y=0;y<12;y++) begin : rows
        for(genvar x=0;x<12;x++) begin : cols
            always_ff @(posedge clk) begin
                if (col_ready && col_valid)
                    patch[y][x]<=x==11 ? col[9*y+:9] : patch[y][(x+1)%12];
                else if (step && !reset && (phase==PROJECT || phase==FILTER)) begin
                    if (cx!=7) patch[y][x]<=patch[y][(x+1)%12];
                    else if (cy!=7) patch[y][x]<=patch[(y+1)%12][(x+5)%12];
                    else patch[y][x]<=patch[(y+5)%12][(x+5)%12];
                end
            end
        end
    end
    // For each orientation, add the centered pixel to its projected line.
    logic [3:0] label [0:7];
    wire [3:0] X={1'b0,cx}, Y={1'b0,cy};
    always_comb begin
        label[0]=X+Y;
        label[1]=Y+(X>>1);
        label[2]=Y;
        label[3]=3+Y-(X>>1);
        label[4]=7+Y-X;
        label[5]=3+X-(Y>>1);
        label[6]=X;
        label[7]=X+(Y>>1);
    end
    function automatic [9:0] weight(input logic [2:0] orientation,input logic [3:0] pos);
        // 840 divided by the count of pixels in each projected line.
        if (orientation[0]) case(pos)
            0,10:weight=420;
            1,9:weight=210;
            2,8:weight=140;
            3,4,5,6,7:weight=105;
            default:weight=0;
        endcase
        else if (orientation[1]) weight=pos<8 ? 105 : 0;
        else case(pos)
            0,14:weight=840;
            1,13:weight=420;
            2,12:weight=280;
            3,11:weight=210;
            4,10:weight=168;
            5,9:weight=140;
            6,8:weight=120;
            7:weight=105;
            default:weight=0;
        endcase
    endfunction
    wire signed [7:0] centered=$signed(patch[2][2][7:0]^8'h80);
    logic [29:0] score[0:7];
    for(genvar k=0;k<8;k++) begin : proj
        logic signed [11:0] lines[0:14];
        for(genvar j=0;j<15;j++) begin : bin
            always_ff @(posedge clk) begin
                if (start && ready) lines[j]<=0;
                else if (phase==PROJECT && label[k]==j)
                    lines[j]<=lines[j]+12'(centered);
            end
        end
        logic signed [11:0] line_q;
        logic [9:0] factor0,factor1;
        logic [20:0] square;
        logic [29:0] weighted;
        always_ff @(posedge clk) begin
            if (phase==ENERGY && serial<15) begin
                line_q<=lines[serial[3:0]];
                factor0<=weight(3'(k),serial[3:0]);
            end
            square<=21'(line_q*line_q);
            factor1<=factor0;
            weighted<=square*factor1;
            if (start && ready) score[k]<=0;
            else if (phase==ENERGY && serial>=3) score[k]<=score[k]+weighted;
        end
    end
    logic [29:0] best;
    logic [19:0] variance;
    logic [4:0] factor;
    function automatic [3:0] log_cap(input logic [19:0] v);
        log_cap=0;
        for(int j=7;j<=19;j++)if(v[j])log_cap=(j>=18 ? 4'd12 : 4'(j-6));
    endfunction
    // Tap offsets for the 8 AV1 orientations. Index 2 is horizontal,
    // index 6 vertical. A missing sample contributes zero weight.
    function automatic [8:0] tap(input logic [2:0] d,input logic outer,minus);
        int a,b;
        begin
            a=minus ? -1 : 1;
            b=outer ? 2*a : a;
            case(d)
                0:tap=patch[2-b][2+b];
                1:tap=patch[outer ? 2-a : 2][2+b];
                2:tap=patch[2][2+b];
                3:tap=patch[outer ? 2+a : 2][2+b];
                4:tap=patch[2+b][2+b];
                5:tap=patch[2+b][outer ? 2+a : 2];
                6:tap=patch[2+b][2];
                7:tap=patch[2+b][outer ? 2-a : 2];
                default:tap=9'h100;
            endcase
        end
    endfunction
    function automatic [7:0] smaller(input logic [7:0] a,b);
        return a<b ? a : b;
    endfunction
    function automatic [7:0] larger(input logic [7:0] a,b);
        return a>b ? a : b;
    endfunction
    function automatic [3:0] bound(input logic [7:0] mag,input logic [3:0] th);
        logic [7:0] reduced;
        logic [7:0] rem;
        // Damping minus floor(log2(th)). Damping is fixed to five.
        reduced=th[3] ? mag>>2 : th[2] ? mag>>3 : th[1] ? mag>>4 : mag>>5;
        rem=(8'(th)>reduced) ? 8'(th)-reduced : 0;
        return 4'(mag<rem ? mag : rem);
    endfunction
    wire [2:0] axis_dir=strength==0 ? 3'd0 : direction;
    logic [7:0] center0,center1,center2,center3,center4;
    logic [7:0] lo1[0:11],hi1[0:11];
    logic signed [7:0] change[0:11];
    for (genvar k=0;k<12;k++) begin : taps
        wire [2:0] orientation = k<4 ? axis_dir : k<8 ? axis_dir+3'd2 : axis_dir-3'd2;
        wire [3:0] th=k<4 ? adjusted : {1'b0,sec};
        wire [2:0] coeff=k<4 ? (adjusted[0] ? 3'd3 : (k%4<2 ? 3'd4 : 3'd2)) :
                                                (k%4<2 ? 3'd2 : 3'd1);
        logic [8:0] sample;
        logic [7:0] mag;
        logic negative;
        wire [7:0] value=sample[8] ? center0 : sample[7:0];
        wire [6:0] amp=bound(mag,th)*coeff;
        always_ff @(posedge clk) if(step) begin
            sample<=tap(orientation, k%4>=2, k%2==1);
            negative<=value<center0;
            mag<=value<center0 ? center0-value : value-center0;
            lo1[k]<=smaller(value,center0);
            hi1[k]<=larger(value,center0);
            change[k]<=negative ? -$signed({1'b0,amp}) : $signed({1'b0,amp});
        end
    end
    logic [7:0] lo2 [0:5],hi2[0:5],lo3[0:2],hi3[0:2],lo4,hi4;
    logic signed [9:0] subs[0:2];
    logic signed [10:0] total;
    for (genvar k=0;k<6;k++) begin : pairs
        always_ff @(posedge clk) if(step) begin
            lo2[k]<=smaller(lo1[k*2],lo1[k*2+1]);
            hi2[k]<=larger(hi1[k*2],hi1[k*2+1]);
        end
    end
    for (genvar k=0;k<3;k++) begin : groups
        always_ff @(posedge clk) if(step) begin
            lo3[k]<=smaller(lo2[k*2],lo2[k*2+1]);
            hi3[k]<=larger(hi2[k*2],hi2[k*2+1]);
            subs[k]<=10'(change[k*4])+10'(change[k*4+1])+10'(change[k*4+2])+10'(change[k*4+3]);
        end
    end
    logic [5:0] tags[0:4];
    logic [4:0] pipe;
    wire signed [10:0] rounded=(total+11'sd8-(total[10] ? 11'sd1 : 11'sd0))>>>4;
    wire signed [10:0] value_out=$signed({3'b0,center4})+rounded;
    always_ff @(posedge clk) begin
        if(reset) begin pipe<=0; valid<=0; end
        else if (step) begin
            center0<=patch[2][2][7:0];center1<=center0;center2<=center1;
            center3<=center2;center4<=center3;
            lo4<=smaller(lo3[2],smaller(lo3[0],lo3[1]));
            hi4<=larger(hi3[2],larger(hi3[0],hi3[1]));
            total<=11'(subs[0])+11'(subs[1])+11'(subs[2]);
            tags[0]<=serial;
            for(int k=1;k<5;k++)tags[k]<=tags[k-1];
            pipe<={pipe[3:0],phase==FILTER};
            valid<=pipe[4]; index<=tags[4];
            if(value_out<$signed({3'b0,lo4})) pixel<=lo4;
            else if(value_out>$signed({3'b0,hi4})) pixel<=hi4;
            else pixel<=value_out[7:0];
        end
    end
    always_ff @(posedge clk) begin
        if (reset) begin phase<=IDLE;serial<=0; end
        else if(step) case(phase)
            IDLE: if(start) begin
                phase<=LOAD;serial<=0;strength<=level;sec<=secondary;
                direction<=0;best<=0;
            end
            LOAD: if(col_valid) begin
                if(serial==11) begin serial<=0;phase<=PROJECT;end
                else serial<=serial+1'b1;
            end
            PROJECT: begin
                serial<=serial+1'b1;
                if(&serial) phase<=ENERGY;
            end
            ENERGY: begin
                if(serial==17) begin phase<=SELECT_DIR;serial<=0;end
                else serial<=serial+1'b1;
            end
            SELECT_DIR: begin
                if(score[cx]>best)begin best<=score[cx];direction<=cx;end
                if(serial==7)phase<=VARIANCE;
                else serial<=serial+1'b1;
            end
            VARIANCE: begin
                variance<=20'((best-score[direction^3'd4])>>10);
                phase<=SCALE;
            end
            SCALE: begin
                factor<=variance==0 ? 0 : 5'd4+5'(log_cap(variance));
                phase<=STRENGTH;
            end
            STRENGTH: begin
                adjusted<=4'((8'(strength)*8'(factor)+8'd8)>>4);
                serial<=0;phase<=FILTER;
            end
            FILTER: begin
                serial<=serial+1'b1;
                if(&serial)phase<=DRAIN;
            end
            DRAIN: if(valid && take && &index) phase<=IDLE;
            default:phase<=IDLE;
        endcase
    end
endmodule
