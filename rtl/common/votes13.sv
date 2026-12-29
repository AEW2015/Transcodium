`timescale 1ns/1ps
// Exact two best nonzero integer vectors by decreasing count, raster tie.
// Start before launching the first joined search. Clearing fits in its
// 1921 clocks. Each accepted vote uses a synchronous read then write.
module votes13 (
    input wire clk,reset,start,valid,
    input wire signed [5:0] dx,dy,
    output wire ready,
    output wire [13:0] mode0,mode1
);
    logic [8:0] count[0:1023],current;
    logic [9:0] clear_addr,key,first,second;
    logic [8:0] high,low;
    logic clearing,writing;
    function automatic [5:0] mag(input signed [5:0] x);
        mag=x[5]?-x:x;
    endfunction
    wire active=(dx!=0||dy!=0)&&({1'b0,mag(dx)}+{1'b0,mag(dy)}<=7'd15);
    wire [9:0] addr={dy[4:0]+5'd15,dx[4:0]+5'd15};
    function automatic [13:0] unpack_mv(input [9:0] k);
        unpack_mv={{1'b0,k[9:5]}-6'd15,1'b0,{1'b0,k[4:0]}-6'd15,1'b0};
    endfunction
    assign mode0=high==0?14'b0:unpack_mv(first);
    assign mode1=low==0?14'b0:unpack_mv(second);
    assign ready=!clearing&&!writing;
    wire [8:0] votes=current+9'd1;
    always_ff @(posedge clk)begin
        current<=count[addr];
        if((clearing||writing)&&!reset)
            count[clearing?clear_addr:key]<=clearing?9'd0:votes;
        if(reset||start)begin
            clearing<=start;clear_addr<=0;writing<=0;
            high<=0;low<=0;first<=0;second<=0;
        end else if(clearing)begin
            clear_addr<=clear_addr+1'b1;
            if(&clear_addr)clearing<=0;
        end else if(writing)begin
            writing<=0;
            if(votes>high||(votes==high&&key<first))begin
                high<=votes;first<=key;
                if(key!=first)begin low<=high;second<=first;end
            end else if(votes>low||(votes==low&&key<second))begin
                low<=votes;second<=key;
            end
        end else if(valid&&active)begin
            key<=addr;writing<=1;
        end
    end
endmodule
