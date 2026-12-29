`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
`timescale 1ns/1ps
// One 48x48 rolling window. Each row has two pages of 24 bytes.
// The two searches address independent strips after the shared load.
// At most 22 consecutive bytes are needed, starting at any alignment.
module center13(
    input wire fetch_data,save_a,save_b,
    input wire [8:0] idx_a,idx_b,
    input wire [137:0] input_a,
    input wire [124:0] input_b,
    output wire [137:0] output_a,
    output wire [124:0] output_b,
    input wire clk,reset,load,
    input wire [1:0] bank,origin,
    input wire [5:0] line_no,
    input wire [127:0] in_data,
    input wire iread,qread,
    input wire [5:0] iy,qy,ix,qx,
    output wire [175:0] istripe,
    output wire [159:0] qstripe
);
    wire [6:0] ia={1'b0,origin,4'd0}+{1'b0,ix};
    wire [6:0] qa={1'b0,origin,4'd0}+{1'b0,qx};
    wire [191:0] irow,qrow;
    // Window rows use 0..111. The two disjoint upper ranges
    // store the 300 candidate and 300 history words respectively.
    // XOR with 384 keeps all 300 history addresses above 127.
    wire [143:0] ca={6'd0,input_a},cb={19'd0,input_b};
    wire [143:0] cand_bus,history_bus;
    assign output_a=cand_bus[137:0];
    assign output_b=history_bus[124:0];
    for(genvar b=0;b<12;b++)begin: strips
        localparam integer GROUP=b/4;
        // Each bank sees either the low or high half of the
        // current word at two of the three 16-byte positions.
        localparam [1:0] LO=GROUP==0?0:GROUP==1?2:1;
        localparam [1:0] HI=GROUP==0?1:GROUP==1?0:2;
        wire write_one=load&&(bank==LO||bank==HI);
        wire [15:0] wd=bank==HI?in_data[64+16*(b%4)+:16]:in_data[16*(b%4)+:16];
        wire page=GROUP==0?bank==1:bank==2;
        // Page toggles just beyond each copy of the bank in the
        // unrolled 0..67 byte address space. Group rotation below
        // puts the first byte in the low 64-bit group.
        wire ip=(ia[6:1]>b)^(ia[6:1]>b+12)^(ia[6:1]>b+24);
        wire qp=(qa[6:1]>b)^(qa[6:1]>b+12)^(qa[6:1]>b+24);
        wire [6:0] a=load?{page,line_no}:{ip,iy};
        wire [6:0] z={qp,qy};
        wire [17:0] iv,qv;
        if(b<8)begin: both
            wire [9:0] ra=(fetch_data||save_a)?{1'b1,idx_a}:{3'd0,a};
            wire [9:0] rb=(fetch_data||save_b)?{1'b0,idx_b^9'd384}:{3'd0,z};
            wire [17:0] da=save_a?ca[18*b+:18]:{2'b0,wd};
            bank13 memory(.clk,.ra,.rb,.da,.db(cb[18*b+:18]),
                .cea(iread||write_one||fetch_data||save_a),.ceb(qread||fetch_data||save_b),
                .wea(write_one||save_a),.web(save_b),.iv,.qv);
            assign cand_bus[18*b+:18]=iv;
            assign history_bus[18*b+:18]=qv;
        end else begin: pixels_only
            bank13 memory(.clk,.ra({3'd0,a}),.rb({3'd0,z}),.da({2'b0,wd}),.db(18'd0),
                .cea(iread||write_one),.ceb(qread),.wea(write_one),.web(1'b0),.iv,.qv);
        end
        assign irow[16*b+:16]=iv[15:0];
        assign qrow[16*b+:16]=qv[15:0];
    end
    rotate13 ialign(.clk,.pos(ia),.row(irow),.stripe(istripe));
    wire [175:0] pixels;
    rotate13 qalign(.clk,.pos(qa),.row(qrow),.stripe(pixels));
    assign qstripe=pixels[159:0];
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(fetch_data||save_a||save_b)begin
            assert(!iread&&!qread&&!load);
            assert(idx_a<300&&idx_b<300&&(idx_b^9'd384)>=128);
        end
        if(load)assert(!iread&&!qread&&bank<3&&line_no<48);
        if(iread)assert(iy<48&&ix<=32);
        if(qread)assert(qy<48&&qx<=34);
    end
`endif
endmodule

module rotate13(
    input wire clk,
    input wire [6:0] pos,
    input wire [191:0] row,
    output logic [175:0] stripe
);
    logic [1:0] group_id;
    logic [2:0] fine,residual;
    wire [191:0] aligned=group_id==0?row:group_id==1?{row[63:0],row[191:64]}:
                                                     {row[127:0],row[191:128]};
    logic [231:0] region;
    wire [231:0] shifted=region>>{residual,3'b000};
    always_ff @(posedge clk)begin
        case(pos[6:3])
            0,3,6:group_id<=0;
            1,4,7:group_id<=1;
            default:group_id<=2;
        endcase
        fine<=pos[2:0];
        region<={aligned[39:0],aligned};
        residual<=fine;
        stripe<=shifted[175:0];
    end
endmodule

module bank13(
    input wire clk,cea,ceb,wea,web,
    input wire [9:0] ra,rb,
    input wire [17:0] da,db,
    output wire [17:0] iv,qv
);
`ifdef CENTER_DP13
    DP16K #(.DATA_WIDTH_A("X18"),.DATA_WIDTH_B("X18"),.OUTREG_A("BYPASSED"),
        .OUTREG_B("BYPASSED"),.GSR("DISABLED"),.RESETMODE_A("SYNC"),
        .RESETMODE_B("SYNC"),.CSDECODE_A("000"),.CSDECODE_B("000")) ebr(
        .CLKA(clk),.CEA(cea),.WEA(wea),.RSTA(1'b0),.CSA(3'b111),
        .DIA(da),.ADA({ra,4'hf}),.DOA(iv),
        .CLKB(clk),.CEB(ceb),.WEB(web),.RSTB(1'b0),.CSB(3'b111),
        .DIB(db),.ADB({rb,4'hf}),.DOB(qv));
`else
    logic [17:0] mem[0:1023],i,q;
    always_ff @(posedge clk)begin
        if(cea)begin
            if(wea)mem[ra]<=da;
            else i<=mem[ra];
        end
        if(ceb)begin
            if(web)mem[rb]<=db;
            else q<=mem[rb];
        end
    end
    assign iv=i;
    assign qv=q;
`endif
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(cea&&ceb&&(wea||web))assert(ra!=rb);
`endif
endmodule
