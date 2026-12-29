`timescale 1ns/1ps
module kernel42(
 input wire clk,reset,in_valid,emit,first_row,last,
 input wire [1:0] plane,input wire [3:0] col,
 input wire [2:0] xmode,ymode,
 input wire [55:0] pixels,input wire [7:0] source,
 input wire clear,start,
 input wire [13:0] center,previous,east,south,
 input wire has_east,has_south,input wire [3:0] length,
 output wire done,output wire [13:0] picked,
 output wire out_valid,output wire [71:0] result,output wire ready,output wire [1:0] side,output wire [224:0] distortion
);
 score42 scorer(.clk,.reset,.in_valid,.emit,.first_row,.last,.plane,.col,.xmode,.ymode,
    .pixels,.source,.out_valid,.result,.ready,.side,.distortion);
 choose42 selector(.clk,.reset,.clear,.push(ready),.start,.plane(side),.costs(distortion),
    .center,.previous,.east,.south,.has_east,.has_south,.length,.done,.picked);
endmodule
