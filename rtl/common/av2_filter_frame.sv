`timescale 1ns/1ps
// Compact four-line tile. All boundary sample pairs fit in 56 bytes.
// Read both sides before scoring. Modify only corresponding byte lanes
// on writeback, preserving other groups and mirrored row halves.
module av2_filter_frame #(
    parameter integer WIDTH=320, HEIGHT=240
) (
    input logic clk, reset, start,
    input logic [5:0] q,side,
    output logic finished,
    output wire rd, wr,
    output wire [12:0] address,
    input wire [255:0] from_ram,
    output wire [255:0] to_ram
);
    localparam integer COLS=WIDTH/16, ROWS=((HEIGHT+63)/64)*4;
    typedef enum logic [3:0] {IDLE,LOAD,FLUSH,MEASURE,PICK,TEST,LIMIT,MULT,
                              INIT,UPDATE,READ,WRITE,NEXT,PRELOAD} state_t;
    state_t state;
    logic horizontal,last_line;
    logic [5:0] x,y;
    logic [1:0] group_id,line_id;
    logic [2:0] k;
    logic [3:0] index,issued;
    wire [2:0] width;
    wire [5:0] px=x-(horizontal ? 6'd0 : 6'd1);
    wire [5:0] py=y-(horizontal ? 6'd1 : 6'd0);
    function automatic [9:0] ordinal(input logic [5:0] bx,by);
        ordinal=10'(by[5:2])*10'(WIDTH/4)+{2'd0,bx[5:2],by[1],bx[1],by[0],bx[0]};
    endfunction
    wire [2:0] row=horizontal ? index[3:1] : ({group_id[0],index[2:1]}^{3{group_id[1]}});
    assign address={index[0] ? ordinal(x,y) : ordinal(px,py),row};
    assign rd=state==LOAD || state==READ;
    assign wr=state==WRITE;
    wire capture=state==FLUSH || (state==LOAD && index!=0);
    logic [7:0] left[0:3][0:6],right[0:3][0:6];
    wire [7:0] a[0:3],b[0:3];
    wire [43:0] changes;
    wire [31:0] quartet[0:3];
    wire [31:0] center_samples=quartet[line_id];
    av2_deblock kernel(
        .clk,.sample(state==MEASURE),.last_line,.k,
        .p(last_line ? a[3] : a[0]),.r(last_line ? b[3] : b[0]),.q,.side,
        .choose(state==PICK),.measure_slope(state==TEST),.prepare(state==LIMIT),
        .product(state==MULT),.initialize(state==INIT),.scale_up(state==PRELOAD),.step(state==UPDATE),
        .center_samples,.line_id,.width,.changes
    );
    function automatic [7:0] clip(input logic signed [10:0] v);
        clip=v[10] ? 0 : |v[9:8] ? 8'd255 : v[7:0];
    endfunction
    wire [7:0] vert[0:6],horiz[0:3];
    for(genvar j=0;j<7;j++)begin: input_cols
        wire [15:0] pair=issued[0] ? from_ram[16*j+:16] : from_ram[(15-j)*16+:16];
        assign vert[j]=group_id[1] ? pair[15:8] : pair[7:0];
    end
    for(genvar i=0;i<4;i++)begin: lines
        wire [15:0] pair=from_ram[{group_id,6'b0}+16*i+:16];
        assign horiz[i]=issued[0] ? pair[7:0] : pair[15:8];
        assign a[i]=left[i][0];
        assign b[i]=right[i][0];
        assign quartet[i]={right[i][1],right[i][0],left[i][1],left[i][0]};
        wire signed [10:0] change=changes[11*i+:11];
        wire [7:0] p=clip($signed({3'b0,a[i]})+change);
        wire [7:0] r=clip($signed({3'b0,b[i]})-change);
        // Rotate on the endpoint scan. During the correction phase
        // insert the clipped pair instead, and rotate again on output.
        wire vertical_load=capture && !horizontal && issued[2:1]==i;
        wire shift_both=state==MEASURE || state==UPDATE ||
                        (horizontal && state==WRITE && index[0]);
        wire [7:0] lp=state==MEASURE ? a[i] : state==UPDATE ? p : horiz[i];
        wire [7:0] rq=state==MEASURE ? b[i] : state==UPDATE ? r : horiz[i];
        for(genvar j=0;j<7;j++)begin: pairs
            wire [7:0] l_next,r_next;
            if(j==6)begin
                assign l_next=lp;assign r_next=rq;
            end else begin
                assign l_next=left[i][j+1];
                assign r_next=right[i][j+1];
            end
            always_ff @(posedge clk) begin
                if(vertical_load && !issued[0])left[i][j]<=vert[j];
                else if(shift_both || (capture && horizontal && !issued[0]))left[i][j]<=l_next;
                if(vertical_load && issued[0])right[i][j]<=vert[j];
                else if(shift_both || (capture && horizontal && issued[0]))right[i][j]<=r_next;
            end
        end
    end
    wire [7:0] h_out[0:3];
    for(genvar i=0;i<4;i++)begin : out_lines
        assign h_out[i]=index[0] ? right[i][1] : left[i][1];
    end
    wire [47:0] left_edge[0:3],right_edge[0:3];
    for(genvar i=0;i<4;i++)begin: stored
        for(genvar j=0;j<6;j++)begin: point
            assign left_edge[i][8*j+:8]=left[i][j+1];
            assign right_edge[i][8*j+:8]=right[i][j+1];
        end
    end
    wire [47:0] prev_edge=left_edge[index[2:1]];
    wire [47:0] next_edge=right_edge[index[2:1]];
    for(genvar i=0;i<16;i++)begin: out_cols
        wire [7:0] data;
        wire active;
        if(i<6)begin
            assign active=index[0];
            assign data=next_edge[8*i+:8];
        end else if(i>=10)begin
            assign active=!index[0];
            assign data=prev_edge[8*(15-i)+:8];
        end else begin
            assign active=0;
            assign data=0;
        end
        for(genvar half=0;half<2;half++)begin: halves
            wire h_write=group_id==2'(i/4) && index[0]!=half;
            wire v_write=active && group_id[1]==half;
            assign to_ram[16*i+8*half+:8]=horizontal && h_write ? h_out[i%4] :
                                        !horizontal && v_write ? data :
                                        from_ram[16*i+8*half+:8];
        end
    end
    always_ff @(posedge clk) begin
        if(reset)begin state<=IDLE;finished<=0;end
        else case(state)
            IDLE:if(start)begin
                state<=LOAD;finished<=0;
                x<=1;y<=0;horizontal<=0;group_id<=0;index<=0;
            end
            LOAD:begin
                issued<=index;
                index<=index+1'b1;
                if(index==(horizontal ? 13 : 7))state<=FLUSH;
            end
            FLUSH:begin state<=MEASURE;k<=0;last_line<=0;end
            MEASURE:begin
                if(k==6)begin
                    k<=0;last_line<=1;
                    if(last_line)state<=PICK;
                end else k<=k+1'b1;
            end
            PICK:begin line_id<=0;state<=TEST;end
            TEST:state<=width==0 ? NEXT : LIMIT;
            LIMIT:state<=MULT;
            MULT:begin
                if(&line_id)state<=INIT;
                else begin line_id<=line_id+1'b1;state<=TEST;end
            end
            INIT:begin k<=0;state<=PRELOAD;end
            PRELOAD:if(k==5)begin k<=0;state<=UPDATE;end else k<=k+1'b1;
            UPDATE:if(k==5)begin index<=0;state<=READ;end else k<=k+1'b1;
            READ:state<=WRITE;
            WRITE:begin
                if(index==(horizontal ? 11 : 7))state<=NEXT;
                else begin index<=index+1'b1;state<=READ;end
            end
            NEXT:begin
                group_id<=group_id+1'b1;index<=0;state<=LOAD;
                if(&group_id)begin
                    if(x!=6'(COLS-1))x<=x+1'b1;
                    else if(y!=6'(ROWS-1))begin x<=horizontal ? 0 : 1;y<=y+1'b1;end
                    else if(!horizontal)begin horizontal<=1;x<=0;y<=1;end
                    else begin finished<=1;state<=IDLE;end
                end
            end
            default:state<=IDLE;
        endcase
    end
endmodule
