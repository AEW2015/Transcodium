`timescale 1ns/1ps
// One long-window feed drives both the five sparse winners and the
// older 16x16 integer SAD search. Inputs cost only one transfer.
module split_join13 #(parameter integer PROFILE=0)(
    input wire fetch_data,save_a,save_b,
    input wire [8:0] idx_a,idx_b,
    input wire [137:0] input_a,
    input wire [124:0] input_b,
    output wire [137:0] output_a,
    output wire [124:0] output_b,
    input wire clk,reset,in_valid,row_start,
    input wire [127:0] in_data,
    output wire in_ready,out_valid,
    input wire out_ready,
    output wire [29:0] compact_dx,compact_dy,
    output wire [34:0] dx,dy,
    output wire [109:0] metric,
    output wire [9:0] probes,
    output wire signed [5:0] int_dx,int_dy,
    output wire [15:0] sad
);
    wire valid_q,valid_i,ready_i;
    wire [127:0] prior_east;
    wire valid_compact,ready_compact;
    assign out_valid=valid_q&&valid_i&&valid_compact;
    wire push=in_valid&&in_ready;
    wire pop=out_valid&&out_ready;
    reach13 #(.PROFILE(PROFILE),.FEED(1)) q(
        .clk,.reset,.in_valid,.row_start,.in_data,.in_ready,
        .out_valid(valid_q),.out_ready(pop),.dx,.dy,.metric,.probes,.prior_east);

    logic current,full;
    logic [6:0] row;
    logic [2:0] column;
    logic forward_valid,forward_start,prior;
    logic [127:0] current_data;
    wire inner=row>=16 && row<64 && (!full || (column>=1 && column<=3));
    always_ff @(posedge clk)begin
        if(reset||pop)begin
            row<=0;column<=0;current<=1;forward_valid<=0;
        end else begin
            forward_valid<=push&&(current||inner);
            if(push)begin
                current_data<=in_data;
                forward_start<=row_start;
                prior<=!current&&!full;
                if(current)begin
                    if(row==0)full<=row_start;
                    if(row==15)begin current<=0;row<=0;end
                    else row<=row+1'b1;
                end else if(!full||column==4)begin
                    column<=0;row<=row+1'b1;
                end else column<=column+1'b1;
            end
        end
    end
    // Reuse the integer engine's extracted 48x48 input. The first
    // center arrives 16 long rows into the east transfer. The compact
    // result is held until all three engines retire together.
    wire load,iread,qread;
    wire [1:0] bank_id,origin_id;
    wire [5:0] write_line,ix,iy,qx,qy;
    wire [175:0] istripe;
    wire [159:0] qstripe;
    wire [127:0] word=prior?prior_east:current_data;
    center13 ram(.fetch_data,.save_a,.save_b,.idx_a,.idx_b,.input_a,.input_b,.output_a,.output_b,.clk,.reset,.load,.bank(bank_id),.origin(origin_id),.line_no(write_line),
                 .in_data(word),.iread,.qread,.iy,.qy,.ix,.qx,.istripe,.qstripe);
    qscan13 compact(.qx,.qy,.qread,.stripe(qstripe),
        .clk,.reset,.in_valid(forward_valid),.row_start(forward_start),
        .in_data(word),.in_ready(ready_compact),
        .out_valid(valid_compact),.out_ready(pop),.dx(compact_dx),.dy(compact_dy),
        .metric(),.probes());
    iscan13 i(.ix,.iy,.iread,.stripe(istripe),
        .load,.bank_id,.origin_id,.write_line,
        .clk,.reset,.in_valid(forward_valid),.row_start(forward_start),
        .in_data(prior?prior_east:current_data),.in_ready(ready_i),
        .out_valid(valid_i),.out_ready(pop),.dx(int_dx),.dy(int_dy),.sad);
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(forward_valid)assert(ready_i&&ready_compact);
        if(valid_q&&valid_i)assert(valid_compact);
        if(push)assert(row<80);
        if(pop)assert(row==80);
    end
`endif
endmodule
