`timescale 1ns/1ps
// Exact wide search plus the five constant early scores. After every
// source and long-window group, issue 8 rows of U,V (8 bytes each), 22
// rows of reference Y (two words each), then 14 rows each of reference
// U and V (one word each). All reference patches start at (-3,-3) on
// their own plane. The caller clamps borders to the padded reference.
module split_shared13(input wire [167:0] aperture,
    input wire fetch_data,save_a,save_b,
    input wire [8:0] idx_a,idx_b,
    input wire [137:0] input_a,
    input wire [124:0] input_b,
    output wire [137:0] output_a,
    output wire [124:0] output_b,
    input wire compensate,
    input wire [5:0] pred_cmd,
    output wire pred_done_word,
    output wire [31:0] pred_pixels,
    input wire [71:0] pred_samples,
    input wire clk,reset,word_valid,row_start,late,
    output wire late_result,
    output wire [4:0] late_tag,
    output wire [24:0] late_cost,
    input wire [127:0] in_data,
    output wire in_ready,out_valid,
    input wire out_ready,
    output wire [29:0] compact_dx,compact_dy,
    output wire [34:0] dx,dy,
    output wire [109:0] metric,
    output wire [9:0] probes,
    output wire signed [5:0] int_dx,int_dy,
    output wire [15:0] sad,
    output wire [124:0] scores,
    output logic scored
);
    wire in_valid=word_valid&&!late;
    wire searching_ready,found;
    wire retire=out_valid&&out_ready;
    logic [4:0] current;
    logic [6:0] words;
    wire loaded=words==80;
    assign in_ready=late?(searching_ready&&current==0):(searching_ready||!loaded);
    assign out_valid=found&&scored;
    split_join13 #(.PROFILE(0)) search(.fetch_data,.save_a,.save_b,.idx_a,.idx_b,.input_a,.input_b,.output_a,.output_b,
        .clk,.reset,.in_valid(in_valid&&searching_ready),.row_start,.in_data,
        .in_ready(searching_ready),.out_valid(found),.out_ready(retire),
        .dx,.dy,.compact_dx,.compact_dy,.metric,.probes,.int_dx,.int_dy,.sad);
    // The separate small banks remove all contention with the scan.
    // Source V follows U in the upper half of source rows 16..23.
    (* syn_ramstyle="block_ram",ram_style="block" *) logic [127:0] src[0:23];
    (* syn_ramstyle="block_ram",ram_style="block" *) logic [127:0] ref_lo[0:49];
    (* syn_ramstyle="block_ram",ram_style="block" *) logic [47:0] ref_hi[0:21];

    wire [5:0] write_y=words<52 ? words[6:1]-6'd4 : 6'(words-7'd30);
    wire extra=in_valid&&!searching_ready&&!loaded;
    always_ff @(posedge clk)begin
        if(reset||retire)begin
            words<=0;current<=0;
        end else begin
            if(extra)words<=words+1'b1;
            if(in_valid&&searching_ready&&current<16)current<=current+1'b1;
        end
        if(in_valid&&searching_ready&&current<16)src[current]<=in_data;
        else if(extra&&words<8)src[{2'b10,words[2:0]}]<=in_data;
        if(extra&&words>=8)begin
            if(words<52&&words[0])ref_hi[write_y[4:0]]<=in_data[47:0];
            else ref_lo[write_y]<=in_data;
        end
    end

    // Issue one nine-sample interpolation strip position per cycle.
    // Candidate order is zero, west, east, north, south in half-pixels.
    logic [1:0] plane,column;
    logic [2:0] id;
    logic [4:0] row;
    logic finished;
    wire issue=loaded&&!finished;
    wire yplane=plane==0;
    wire end_row=row==(yplane?20:12);
    wire end_col=column==(yplane?3:1);
    wire [1:0] phase_x=id==1?(yplane?2:3):id==2?(yplane?2:1):0;
    wire [1:0] phase_y=id==3?(yplane?2:3):id==4?(yplane?2:1):0;
    wire [5:0] ref_row=(yplane?6'd0:plane==1?6'd22:6'd36)+{1'b0,row}+6'(id!=3);
    wire [4:0] src_row=row<5?0:row-5'd5+(yplane?5'd0:5'd16);
    wire [1:0] src_col=plane==2?{1'b1,column[0]}:column;
    wire [3:0] ref_col={column,2'b00}+4'(id!=1);
    always_ff @(posedge clk)begin
        if(reset||!loaded||retire)begin
            plane<=0;column<=0;row<=0;id<=0;finished<=0;
        end else if(issue)begin
            if(!end_row)row<=row+1'b1;
            else begin
                row<=0;
                if(!end_col)column<=column+1'b1;
                else begin
                    column<=0;
                    if(id!=4)id<=id+1'b1;
                    else begin
                        id<=0;
                        if(plane!=2)plane<=plane+1'b1;
                        else finished<=1;
                    end
                end
            end
        end
    end
    logic [175:0] line;
    logic [127:0] source;
    logic [1:0] p_q,s_q,fx_q,fy_q;
    logic [3:0] r_q;
    logic [2:0] id_q;
    logic valid_q,first_q,visible_q,last_q;
    always_ff @(posedge clk)begin
        valid_q<=issue&&!reset;
        if(issue)begin
            line<={ref_hi[yplane?ref_row[4:0]:5'b0],ref_lo[ref_row]};
            source<=src[src_row];s_q<=src_col;r_q<=ref_col;
            first_q<=row==0;visible_q<=row>=5;last_q<=end_row&&end_col;
            p_q<=plane;id_q<=id;fx_q<=phase_x;fy_q<=phase_y;
        end
    end
    wire result;
    wire [4:0] tag;
    wire [24:0] cost;
    wire [175:0] strip=line>>{r_q,3'b000};
    // Later phase reuses the same stream, accepting a scored strip
    // every cycle between reset and flush. The sink is always ready.
    wire clear=word_valid&&in_data[118];
    assign late_result=late&&result;
    assign late_tag=tag;
    assign late_cost=cost;
    pair_score33 scorer(.dual(late),.shortcut24(late&&in_data[119]),.compensate,.pred_cmd,.pred_done_word,.pred_pixels,.pred_samples,.global_reset(reset),
        .clk,.reset(reset||(late?clear:!loaded)),
        .valid(late?(word_valid&&!clear):valid_q),.first(late?in_data[115]:first_q),
        .visible(late?in_data[116]:visible_q),.last_strip(late?in_data[117]:last_q),
        .plane(late?in_data[110:109]:p_q),.fx(late?in_data[112:111]:fx_q),
        .fy(late?in_data[114:113]:fy_q),.candidate(late?in_data[108:104]:{2'b00,id_q}),
        .samples(late?aperture[103:0]:{32'b0,strip[71:0]}),
        .source(late?aperture[167:104]:{32'b0,source[32*s_q+:32]}),
        .result,.tag,.distortion(cost));
    logic [24:0] values[0:4];
    for(genvar i=0;i<5;i++)begin
        assign scores[25*i+:25]=values[i];
        always_ff @(posedge clk)if(!late&&result&&tag==i)values[i]<=cost;
    end
    always_ff @(posedge clk)begin
        if(reset||retire)scored<=0;
        else if(!late&&result&&tag==4)scored<=1;
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(extra)assert(current==16);
        if(issue)begin
            assert(src_row<24&&ref_row<50&&id<5&&plane<3);
            if(yplane)begin assert(ref_row<22&&ref_col<=13); end
            else assert(ref_row>=22&&ref_col<=5);
        end
        if(result&&!late)assert(tag<=4);
        if(late)assert(in_ready&&!out_valid&&!scored);
    end
`endif
endmodule
