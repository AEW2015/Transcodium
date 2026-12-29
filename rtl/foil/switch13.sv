`timescale 1ns/1ps
// Autonomous motion field, fixed 320x240, 320x256 coded. Two independent
// ready/valid streams. Accept requests in order and return one response
// for each, in the same order, at least one clock later. No response tags.
// For a source-only read the source position is req_x/req_y. Source planes
// have visible extent. Clamp reference reads to coded extent per plane.
// kind 0: 16 source Y bytes. kind 1: 16 reference bytes on req_plane.
// kind 2: 8 source U then 8 V. kind 3: 9 reference then 4 source bytes
// at src_x/src_y if src_visible. All words are little endian.
module switch13 #(parameter integer EARLY_REJECT=0,NO_GLOBAL=1)(
    input wire found34,finished34,input wire [8:0] cell34,input wire [13:0] aim34,
    output wire wide,fault,
    output wire [8:0] far_count,
    input wire override_previous,
    input wire [13:0] fallback_mv,
    input wire compensate,
    input wire [5:0] pred_cmd,
    output wire pred_done_word,
    output wire [31:0] pred_pixels,
    input wire clk,reset,start,cap1600,has_previous,
    input wire [13:0] global_mv,
    output wire busy,done,
    output wire req_valid,
    input wire req_ready,
    output wire [1:0] req_kind,req_plane,
    output wire signed [9:0] req_x,req_y,src_x,src_y,
    output wire src_visible,
    input wire rsp_valid,
    output wire rsp_ready,
    input wire [167:0] rsp_data,
    input wire mv_ready,
    output wire mv_valid,mv_write,
    output wire [8:0] mv_addr,
    output wire [14:0] mv_data,
    output wire [12:0] map_bits,
    output wire [3:0] passes
);
    localparam [1:0] IDLE=0,LISTS=1,PRICE=2,WRITE=3;
    logic [1:0] state;
    wire scan,joined,row_start,complete,priced,written;
    wire [8:0] map_addr;
    wire [13:0] map_mv;
    wire [2:0] phase;
    wire offer_valid,cached,batch_end;
    wire [4:0] offer_id;
    wire [13:0] offer_mv;
    wire [1:0] scan_kind,scan_plane,late_plane;
    wire signed [9:0] scan_x,scan_y,late_x,late_y;
    wire scan_request,late_request;
    wire go=state==LISTS&&complete;
    wire write_start=state==PRICE&&priced;
    assign done=state==WRITE&&written;
    assign busy=state!=IDLE&&!done;
    wire launch=start&&!busy;
    always_ff @(posedge clk)begin
        if(reset)state<=IDLE;
        else if(launch)state<=LISTS;
        else if(go)state<=PRICE;
        else if(write_start)state<=WRITE;
        else if(done)state<=IDLE;
    end
    // Look ahead independently of the consumption side. No more jobs
    // are issued beyond a search cell or an entire late score batch.
    reader13 windows(.clk,.reset,.start(launch),.joined,.ready(req_ready),
        .valid(scan_request),.row_start,.kind(scan_kind),.plane(scan_plane),
        .x(scan_x),.y(scan_y));
    strips13 #(.LEAD(1)) lookahead(.clk,.reset,.start(launch),.phase,
        .insert(offer_valid&&!cached),.offer_id,.offer_mv,.batch_end,
        .pixels(104'd0),.valid(req_ready),.request(late_request),.plane(late_plane),
        .ref_x(late_x),.ref_y(late_y),.src_x,.src_y,.src_visible,.word_out(),.send(),.sample_id());
    assign req_valid=scan?scan_request:late_request;
    assign req_kind=scan?scan_kind:2'd3;
    assign req_plane=scan?scan_plane:late_plane;
    assign req_x=scan?scan_x:late_x;
    assign req_y=scan?scan_y:late_y;

    split_core13 #(.EARLY_REJECT(EARLY_REJECT),.NO_GLOBAL(NO_GLOBAL)) core(.found34,.finished34,.cell34,.aim34,.compensate,.pred_cmd,.pred_done_word,.pred_pixels,.override_previous,.fallback_mv,.wide,.fault,.far_count,.clk,.reset,.start(launch),.cap1600,.has_previous,.global_mv,
        .word_valid(rsp_valid&&rsp_ready),.row_start,.in_data(rsp_data),.in_ready(rsp_ready),
        .scan,.request(),.plane(),.ref_x(),.ref_y(),.src_x(),.src_y(),.src_visible(),.sample_id(),
        .offer_ready(1'b1),.complete,.go,.done(priced),.map_addr,.map_mv,.map_bits,.passes,
        .pass_end(),.price(),.pass_bits(),.trace_valid(),.index(),.trace_mv(),
        .rd_en(1'b0),.rd_cell(9'd0),.rd_id(5'd0),.rd_motion(),.rd_cost(),.rd_size(),
        .cell_id(),.phase,.offer_valid,.offer_id,.offer_mv,.cached,.cached_cost(),.batch_end,
        .result_ready(),.result(),.tag(),.cost(),.mode0(),.mode1(),.commit(),.size(),
        .winner(),.win_cost(),.win_id(),.joined,.dx(),.dy(),.int_dx(),.int_dy(),.sad());
    writer13 writer(.clk,.reset,.start(write_start),.map_addr,.map_mv,
        .ready(mv_ready),.valid(mv_valid),.mv_write,.mv_addr,.mv_data,.done(written));
`ifndef SYNTHESIS
    logic [12:0] outstanding;
    always_ff @(posedge clk)begin
        if(reset||launch)outstanding<=0;
        else outstanding<=outstanding+13'(req_valid&&req_ready)-13'(rsp_valid&&rsp_ready);
        if(!reset)begin
            if(rsp_valid)assert(outstanding>0);
            if(go||joined||batch_end)assert(outstanding==0);
            if(req_valid&&req_kind==3&&src_visible)assert(src_x[1:0]==0);
            assert(!start||!busy);
        end
    end
`endif
endmodule

`timescale 1ns/1ps
`timescale 1ns/1ps
// Previous raw Y, 6-bit, circular 280-row store. Each 16x16 source cell
// is read exactly once via direct word requests. A grant returns data on
// the next cycle. No output handshake is needed by the indexed target RAM.
module sparse35(
    input wire clk, reset, start, cold,
    output wire request, input wire grant,
    output wire [13:0] address, input wire [127:0] word,
    output wire found, output wire [8:0] cell_id,
    output reg signed [5:0] dx,dy, output reg [13:0] sad,
    output reg finished
);
    localparam [2:0] IDLE=0,FETCH=1,INIT=2,PROBE=3,DRAIN=4,PICK=5,OFFER=6;
    localparam [1:0] GRID=0,FIRST=1,SECOND=2,FULL=3;
    reg [2:0] state;
    reg [1:0] kind;
    reg prime;
    reg [4:0] bx;
    reg [3:0] by,load_y;
    reg [8:0] idx;
    reg [8:0] base,prior;
    function automatic [8:0] wrap(input [9:0] v);
        wrap=v>=280?9'(v-280):v[8:0];
    endfunction
    function automatic [12:0] page_address(input [8:0] r,input [4:0] c);
        page_address=({4'b0,r}<<4)+({4'b0,r}<<2)+13'(c);
    endfunction
    function automatic [9:0] square(input [5:0] v);
        case(v)
            0:square=576;
            1:square=529;
            2:square=484;
            3:square=441;
            4:square=400;
            5:square=361;
            6:square=324;
            7:square=289;
            8:square=256;
            9:square=225;
            10:square=196;
            11:square=169;
            12:square=144;
            13:square=121;
            14:square=100;
            15:square=81;
            16:square=64;
            17:square=49;
            18:square=36;
            19:square=25;
            20:square=16;
            21:square=9;
            22:square=4;
            23:square=1;
            24:square=0;
            25:square=1;
            26:square=4;
            27:square=9;
            28:square=16;
            29:square=25;
            30:square=36;
            31:square=49;
            32:square=64;
            33:square=81;
            34:square=100;
            35:square=121;
            36:square=144;
            37:square=169;
            38:square=196;
            39:square=225;
            40:square=256;
            41:square=289;
            42:square=324;
            43:square=361;
            44:square=400;
            45:square=441;
            46:square=484;
            47:square=529;
            48:square=576;
            default:square=1023;
        endcase
    endfunction
    // The overwrite distance is 40 rows. Even the last row of a
    // newly inserted cell precedes the top search row by one row.
    reg outstanding,buffered;
    reg [95:0] incoming;
    wire read=request&&grant;
    wire fill=buffered&&state==FETCH;
    wire [7:0] line={by,load_y};
    // One address register is ahead of the direct port. Advance only
    // on response consumption so the request remains stable through stalls.
    reg [12:0] cursor;
    assign address={1'b0,cursor};
    always_ff @(posedge clk)begin
        if(reset||start)cursor<=0;
        else if(fill)cursor<=cursor+(load_y!=15?13'd20:bx==19?13'd1:-13'd299);
    end
    assign request=state==FETCH&&!outstanding&&!buffered;
    assign found=state==OFFER&&!prime;
    assign cell_id=idx;
    reg [95:0] cur[0:15];
    reg [95:0] stored;
    reg write;
    reg [12:0] write_addr;
    reg [8:0] load_line;
    always_ff @(posedge clk)begin
        outstanding<=read;
        if(read)load_line<=wrap({1'b0,base}+{2'b0,line});
        if(reset||start)begin buffered<=0;outstanding<=0;end
        else if(outstanding)begin
            for(integer i=0;i<16;i++)incoming[i*6+:6]<=word[i*8+2+:6];
            buffered<=1;
        end else if(fill)buffered<=0;
        write<=!reset&&fill;
        if(fill)begin
            cur[load_y]<=incoming;stored<=incoming;
            write_addr<=page_address(load_line,bx);
        end
    end

    // Probe two x origins per beat on the 13x13 and 7x7 grids.
    // The last 3x3 search uses the same 16 subtractors as one lane.
    reg [3:0] gx,gy,line_idx;
    reg signed [6:0] ox,oy;
    reg [4:0] wait_count;
    reg [5:0] second_x,second_y;
    wire grid=kind==GRID,full=kind==FULL;
    wire [3:0] first_row=grid?2:full?0:1;
    wire [3:0] end_row=grid?14:15;
    wire [3:0] end_x=grid?6:full?2:3;
    wire [3:0] end_y=grid?12:full?2:6;
    wire signed [6:0] x0=ox+$signed(grid?{gx,3'd0}:full?{3'd0,gx}:{2'd0,gx,1'b0});
    wire signed [6:0] x1=x0+(grid?7'sd4:7'sd1);
    wire signed [6:0] yy=oy+$signed(grid?{1'b0,gy,2'd0}:{3'b0,gy});
    wire vrow=yy>=0&&yy<=48;
    wire aok=vrow&&x0>=0&&x0<=48;
    wire bok=vrow&&gx!=end_x&&!full&&x1>=0&&x1<=48;
    // Valid, first, last, grid, full, enable a/b, x0, x1, y, row.
    reg [28:0] m[0:15];
    reg signed [9:0] sx,sy;
    wire signed [5:0] block=sx[9:4];
    wire signed [5:0] adjacent=block+6'sd1;
    function automatic [4:0] clamp(input signed [5:0] x);
        clamp=x<0?5'd0:x>=20?5'd19:x[4:0];
    endfunction
    wire [7:0] clipped=sy<0?8'd0:sy>=240?8'd239:sy[7:0];
    reg [9:0] r1;
    reg [8:0] r2;
    reg [4:0] c1,d1,c2,d2;
    reg [12:0] a3,b3;
    reg [3:0] border[1:5],shift[1:7];
    always_ff @(posedge clk)begin
        m[0]<={!reset&&state==PROBE,line_idx==first_row,line_idx==end_row,
               grid,full,aok,bok,x0[5:0],x1[5:0],yy[5:0],line_idx};
        for(integer i=1;i<=15;i++)begin
            m[i]<=m[i-1];
            if(reset)m[i][28]<=0;
        end
        sx<=$signed({1'b0,bx,4'b0})+10'(x0)-10'sd24;
        sy<=$signed({2'b0,by,line_idx})+10'(yy)-10'sd24;
        r1<={1'b0,prior}+{2'd0,clipped};
        r2<=wrap(r1);
        c1<=clamp(block);d1<=clamp(adjacent);
        c2<=c1;d2<=d1;
        a3<=page_address(r2,c2);b3<=page_address(r2,d2);
        border[1]<={adjacent>=20,adjacent<0,block>=20,block<0};
        for(integer i=2;i<=5;i++)border[i]<=border[i-1];
        shift[1]<=sx[3:0];
        for(integer i=2;i<=7;i++)shift[i]<=shift[i-1];
    end
    // Six pages of six 18-bit true dual port EBRs. Two adjacent
    // apertures with independent address and registered return paths.
    wire [95:0] qa[0:5],qb[0:5];
    reg [2:0] pagea4,pageb4;
    // First mux before the page register. This preserves data and
    // tag latency while limiting each return path to a single bit select
    // on the EBR side of the register.
    wire [2:0] first_pair_a=pagea4[2]?3'd2:pagea4[1]?3'd1:3'd0;
    wire [2:0] first_pair_b=pageb4[2]?3'd2:pageb4[1]?3'd1:3'd0;
    reg [95:0] pair_a[0:2],pair_b[0:2];
    reg [1:0] select_a,select_b;

    wire [95:0] qa5=pair_a[select_a];
    wire [95:0] qb5=pair_b[select_b];
    wire [107:0] wdata={12'd0,stored};
    wire [12:0] ra=write?write_addr:a3;
    for(genvar p=0;p<6;p++)begin:pages
        wire [107:0] a,b;
        wire ena=(write||m[3][28])&&ra[12:10]==p;
        wire enb=m[3][28]&&b3[12:10]==p;
        for(genvar i=0;i<6;i++)begin:banks
            bank13 ram(.clk,.ra(ra[9:0]),.rb(b3[9:0]),
                .cea(ena),.ceb(enb),.wea(write),.web(1'b0),
                .da(wdata[i*18+:18]),.db(18'b0),
                .iv(a[i*18+:18]),.qv(b[i*18+:18]));
        end
        assign qa[p]=a[95:0];assign qb[p]=b[95:0];
    end
    reg [191:0] aperture6,aligned7;
    reg [113:0] stripe8;
    reg [95:0] src8;
    wire [191:0] move7=aperture6>>({1'b0,shift[6][3:2],4'b0}+{2'b0,shift[6][3:2],3'b0});
    wire [191:0] move8=aligned7>>({1'b0,shift[7][1:0],2'b0}+{2'b0,shift[7][1:0],1'b0});
    always_ff @(posedge clk)begin
        pagea4<=a3[12:10];pageb4<=b3[12:10];
        select_a<=first_pair_a[1:0];
        select_b<=first_pair_b[1:0];
        for(integer i=0;i<3;i++)begin
            pair_a[i]<=pagea4[0]?qa[i*2+1]:qa[i*2];
            pair_b[i]<=pageb4[0]?qb[i*2+1]:qb[i*2];
        end
        aperture6[95:0]<=border[5][0]?{16{qa5[5:0]}}:border[5][1]?{16{qa5[95:90]}}:qa5;
        aperture6[191:96]<=border[5][2]?{16{qb5[5:0]}}:border[5][3]?{16{qb5[95:90]}}:qb5;
        aligned7<=move7;stripe8<=move8[113:0];src8<=cur[m[7][3:0]];
    end

    wire [13:0] partial[0:1];
    for(genvar k=0;k<2;k++)begin:lanes
        reg [5:0] one[0:7],other[0:7];
        reg signed [6:0] diff[0:7];
        reg [5:0] mag[0:7];
        reg [6:0] pair[0:3];
        reg [7:0] quad[0:1];
        reg [8:0] row;
        reg [13:0] sum;
        for(genvar i=0;i<8;i++)begin:pixels
            localparam integer A=(i%4)*4+2,B=2*i+1,C=8*k+i;
            always_ff @(posedge clk)begin
                one[i]<=m[8][25]?(i<4?src8[6*A+:6]:6'd0):
                        m[8][24]?src8[6*C+:6]:src8[6*B+:6];
                other[i]<=m[8][25]?(i<4?stripe8[6*(A+4*k)+:6]:6'd0):
                          m[8][24]?stripe8[6*C+:6]:stripe8[6*(B+k)+:6];
                diff[i]<=$signed({1'b0,one[i]})-$signed({1'b0,other[i]});
                mag[i]<=diff[i][6]?-diff[i][5:0]:diff[i][5:0];
            end
        end
        always_ff @(posedge clk)begin
            for(integer i=0;i<4;i++)pair[i]<=7'(mag[i*2])+7'(mag[i*2+1]);
            for(integer i=0;i<2;i++)quad[i]<=8'(pair[i*2])+8'(pair[i*2+1]);
            row<=9'(quad[0])+9'(quad[1]);
            sum<=(m[14][27]?14'b0:sum)+14'(row);
        end
        assign partial[k]=sum;
    end
    // Rank by SAD, squared distance to zero, then raster order.
    reg [10:0] tie0,tie1;
    reg [36:0] pair0,pair1,best,second;
    wire [13:0] total=partial[0]+(m[15][24]?partial[1]:14'b0);
    wire retire=m[15][28]&&m[15][26];
    always_ff @(posedge clk)begin
        tie0<=11'(square(m[14][21:16]))+11'(square(m[14][9:4]));
        tie1<=11'(square(m[14][15:10]))+11'(square(m[14][9:4]));
        if(reset||state==INIT||state==PICK)begin
            pair0<='1;pair1<='1;
            if(state==INIT||kind!=FIRST)begin best<='1;second<='1;end
        end else begin
            if(retire)begin
                pair0<=m[15][23]?{total,tie0,m[15][9:4],m[15][21:16]}:'1;
                pair1<=m[15][22]?{partial[1],tie1,m[15][9:4],m[15][15:10]}:'1;
            end else begin pair0<=pair1;pair1<='1;end
            if(pair0<best)begin second<=best;best<=pair0;end
            else if(pair0<second)second<=pair0;
        end
    end
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=IDLE;prime<=0;finished<=0;base<=0;prior<=0;
            idx<=0;bx<=0;by<=0;load_y<=0;kind<=GRID;
        end else case(state)
            IDLE:if(start)begin
                prime<=cold;finished<=0;idx<=0;bx<=0;by<=0;load_y<=0;
                prior<=base;base<=cold?9'd0:base<40?base+9'd240:base-9'd40;
                state<=FETCH;
            end
            FETCH:if(fill)begin
                load_y<=load_y+1'b1;
                if(load_y==15)state<=prime?OFFER:INIT;
            end
            INIT:begin
                state<=PROBE;gx<=0;gy<=0;line_idx<=2;kind<=GRID;ox<=0;oy<=0;
            end
            PROBE:begin
                if(line_idx!=end_row)line_idx<=line_idx+(grid?4'd4:full?4'd1:4'd2);
                else begin
                    line_idx<=first_row;
                    if(gx!=end_x)gx<=gx+1'b1;
                    else if(gy!=end_y)begin gy<=gy+1'b1;gx<=0;end
                    else begin state<=DRAIN;wait_count<=20;end
                end
            end
            DRAIN:if(wait_count!=0)wait_count<=wait_count-1'b1;
                  else state<=PICK;
            PICK:begin
                gx<=0;gy<=0;line_idx<=kind==SECOND?0:1;
                kind<=kind+1'b1;
                state<=kind==FULL?OFFER:PROBE;
                case(kind)
                    GRID:begin
                        ox<=$signed({1'b0,best[5:0]})-7'sd3;
                        oy<=$signed({1'b0,best[11:6]})-7'sd3;
                        second_x<=second[5:0];second_y<=second[11:6];
                    end
                    FIRST:begin
                        ox<=$signed({1'b0,second_x})-7'sd3;
                        oy<=$signed({1'b0,second_y})-7'sd3;
                    end
                    SECOND:begin
                        ox<=$signed({1'b0,best[5:0]})-7'sd1;
                        oy<=$signed({1'b0,best[11:6]})-7'sd1;
                    end
                    FULL:begin
                        dx<=$signed(best[5:0]-6'd24);
                        dy<=$signed(best[11:6]-6'd24);
                        sad<=best[36:23];
                    end
                endcase
            end
            OFFER:begin
                if(idx==299)begin state<=IDLE;finished<=1;end
                else begin
                    state<=FETCH;idx<=idx+1'b1;
                    if(bx==19)begin bx<=0;by<=by+1'b1;end
                    else bx<=bx+1'b1;
                end
            end
            default:state<=IDLE;
        endcase
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(start)assert(state==IDLE);
        if(write)assert(!m[3][28]&&write_addr<5600);
        if(m[3][28])assert(a3<5600&&b3<5600);
        if(request)assert(address<4800);
        if(found)assert(dx>=-24&&dx<=24&&dy>=-24&&dy<=24&&sad<=16128);
        if(state==PICK)assert(!(&best));
    end
`endif
endmodule

module motion_target34(
    input wire clk,found,
    input wire [8:0] cell_id,
    input wire [13:0] target,
    input wire go,finished,
    input wire [8:0] index,
    input wire wide,
    output wire [13:0] target34,
    output reg [3:0] power34,
    output reg [2:0] offer34
);
    reg many35,clean35,seen38,nonzero38;
    reg [8:0] total35,small35;
    reg v35,first35,last35,hot35,fine35;
    reg [2:0] mode;
    reg [5:0] minimum;
`ifdef TUNE34
    initial begin
        if(!$value$plusargs("gain34=%d",power34))power34=0;
        if(!$value$plusargs("offer34=%d",offer34))offer34=0;
        if(!$value$plusargs("style34=%d",mode))mode=0;
        if(!$value$plusargs("min34=%d",minimum))minimum=8;
    end
`else
    always_comb begin
        power34=many35?(clean35?4'd9:4'd11):{seen38,nonzero38,2'b10};
        offer34=3'd2;
        mode=3'd1;
        minimum=6'd8;
    end
`endif
    reg [13:0] table34 [0:319];
    reg [13:0] q;
    reg valid;
    function automatic [5:0] mag(input [5:0] x);
        mag=x[5]?-x:x;
    endfunction
    wire [5:0] speed=mag(target[5:0])+mag(target[11:6]);
    wire trusted=target[12]&&speed>=minimum;
    // Re-enter at index zero after reset, fallback or a refreshed key.
    // Only a complete 300-entry search can launch the dictionary.
    wire [8:0] add35=(first35?9'd0:total35)+9'(hot35);
    wire [8:0] small_next35=(first35?9'd0:small35)+9'(fine35);
    always @(posedge clk)begin
        v35<=found;
        first35<=cell_id==0;last35<=cell_id==299;
        hot35<=trusted;fine35<=trusted&&target[13];
        if(v35)begin
            total35<=add35;
            small35<=small_next35;
            if(last35)begin
                many35<=|add35[8:7];
                clean35<=|small_next35[8:7];
            end
        end
    end
    wire [1:0] confidence=trusted?2'd1:2'd0;
`ifndef SYNTHESIS
    always @(posedge clk)if(go)
        $fdisplay(32'h80000002,"pressure35 %0d %0d %0d",total35,small35,power34);
`endif
    always @(posedge clk)begin
        if(found)table34[cell_id]<={confidence,target[11:0]};
        q<=table34[index];valid<=index<300;
    end
    reg [4:0] column38;
    reg [11:0] left38;
    reg [6:0] dx38,dy38;
    reg left_hot38,inside38;
    function automatic logic close38(input logic [6:0] d);
        close38=d<=7'd3||d>=7'd125;
    endfunction
    always @(posedge clk)begin
        if(found)begin
            column38<=cell_id==0 ? 1 : column38==19 ? 0 : column38+1'b1;
            dx38<={target[5],target[5:0]}-{left38[5],left38[5:0]};
            dy38<={target[11],target[11:6]}-{left38[11],left38[11:6]};
            inside38<=column38!=0&&left_hot38;
            left_hot38<=trusted;
            left38<=target[11:0];
        end
        if(v35)begin
            if(first35)begin
                seen38<=0;
                nonzero38<=hot35;
            end else begin
                if(inside38&&hot35&&close38(dx38)&&close38(dy38))seen38<=1;
                if(hot35)nonzero38<=1;
            end
        end
    end
    wire enable=(many35||seen38)&&valid&&finished&&(mode[0]||wide);
`ifndef SYNTHESIS
    always @(posedge clk)if(go)begin
        assert(nonzero38==(total35!=0));
        assert(!seen38||total35>=2);
    end
`endif
    assign target34={enable?q[13:12]:2'd0,q[11:0]};
`ifndef SYNTHESIS
    always @(posedge clk)if(go)assert(finished);
`endif
endmodule
