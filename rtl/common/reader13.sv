`timescale 1ns/1ps
// Request exactly the shared13 input window. Keep the column stable
// through consumption of the last patch and retirement of its search.
// Valid/ready advances the request side, independent of response latency.
module reader13(
    input wire clk,reset,start,joined,ready,
    output wire valid,row_start,
    output logic [1:0] kind,plane,
    output logic signed [9:0] x,y
);
    localparam [2:0] IDLE=0,LUMA=1,LONG=2,UV=3,PATCH=4,U=5,V=6,WAITING=7;
    logic [2:0] state,part;
    logic [4:0] col;
    logic [3:0] row;
    logic [6:0] line_no;
    wire signed [9:0] base_x={1'b0,col,4'd0};
    wire signed [9:0] base_y={2'b0,row,4'd0};
    wire signed [9:0] current={3'd0,line_no};
    wire signed [9:0] offset={3'd0,part,4'd0};
    assign row_start=col==0;
    assign valid=state!=IDLE&&state!=WAITING;
    always_comb begin
        kind=1;plane=0;x=base_x;y=base_y+current;
        case(state)
            LUMA:kind=0;
            LONG:begin x=base_x+offset-32;y=base_y+current-32;end
            UV:begin kind=2;plane=1;x=base_x>>>1;y=(base_y>>>1)+current;end
            PATCH:begin x=base_x+offset-3;y=base_y+current-3;end
            U,V:begin plane=state==U?1:2;x=(base_x>>>1)-3;y=(base_y>>>1)+current-3;end
            default:begin x=0;y=0;end
        endcase
    end
    always_ff @(posedge clk)begin
        if(reset||start)begin
            state<=start&&!reset?LUMA:IDLE;
            col<=0;row<=0;line_no<=0;part<=0;
        end else if(joined)begin
            if(col==19)begin
                col<=0;row<=row+1'b1;state<=row==14?IDLE:LUMA;
            end else begin col<=col+1'b1;state<=LUMA;end
        end else if(ready&&valid)begin
            line_no<=line_no+1'b1;
            case(state)
                LUMA:if(line_no==15)begin state<=LONG;line_no<=0;part<=row_start?0:4;end
                LONG:begin
                    if(part!=4)begin part<=part+1'b1;line_no<=line_no;end
                    else if(line_no==79)begin state<=UV;part<=0;line_no<=0;end
                    else part<=row_start?0:4;
                end
                UV:if(line_no==7)begin state<=PATCH;line_no<=0;end
                PATCH:begin
                    if(part==0)begin part<=1;line_no<=line_no;end
                    else begin
                        part<=0;
                        if(line_no==21)begin state<=U;line_no<=0;end
                    end
                end
                U:if(line_no==13)begin state<=V;line_no<=0;end
                V:if(line_no==13)begin state<=WAITING;line_no<=0;end
                default:state<=IDLE;
            endcase
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        assert(!joined||state==WAITING);
        if(valid)assert(col<20&&row<15&&part<=4);
        if(valid&&kind==0)assert(x[3:0]==0);
        if(valid&&kind==2)assert(x[2:0]==0);
    end
`endif
endmodule
