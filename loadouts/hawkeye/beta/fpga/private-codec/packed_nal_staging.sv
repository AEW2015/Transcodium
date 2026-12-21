// Private three-lane, byte-input to packed access-unit word staging.
// Storage is a synchronous FIFO of {last,count,data} words per lane.
// Caller coordinates start with the downstream writer's idle/ownership state.
module packed_nal_staging #(
    parameter int LEADING_WORD_DEPTH=8,
    parameter int MIDDLE_WORD_DEPTH=32768,
    parameter int TRAILING_WORD_DEPTH=16384
)(
    input logic clk,rst,start_valid,output logic start_ready,input logic abort,
    input logic [2:0] in_valid,output logic [2:0] in_ready,
    input logic [2:0][7:0] in_byte,input logic [2:0] in_last,
    output logic out_valid,input logic out_ready,output logic [31:0] out_data,
    output logic [2:0] out_count,output logic out_last,
    output logic picture_done,output logic active,output logic fault
);
    logic [2:0][31:0] partial,assembled;
    logic [2:0][1:0] partial_count;
    logic [2:0] lane_last, fifo_in_ready, fifo_valid, fifo_ready, fifo_push;
    logic [2:0][35:0] fifo_data;
    localparam int MAX_LATER_DEPTH =
        MIDDLE_WORD_DEPTH > TRAILING_WORD_DEPTH ? MIDDLE_WORD_DEPTH : TRAILING_WORD_DEPTH;
    localparam int MAX_WORD_DEPTH =
        LEADING_WORD_DEPTH > MAX_LATER_DEPTH ? LEADING_WORD_DEPTH : MAX_LATER_DEPTH;
    localparam int USED_BITS = $clog2(MAX_WORD_DEPTH)+1;
    logic [USED_BITS-1:0] fifo_used[3];
    logic [2:0][31:0] join_data;
    logic [2:0][2:0] join_count;
    logic [2:0] join_last;
    logic join_fault,clear;
    assign start_ready=!rst&&!abort&&!active;
    assign clear=rst||abort||(start_valid&&start_ready);
    assign out_valid=active&&!abort&&join_valid;
    logic join_valid;
    assign fault=join_fault;
    for(genvar lane=0;lane<3;lane++) begin : lanes
        localparam int WORD_DEPTH = lane==0 ? LEADING_WORD_DEPTH :
            lane==1 ? MIDDLE_WORD_DEPTH : TRAILING_WORD_DEPTH;
        localparam int ADDR_BITS = $clog2(WORD_DEPTH);
        logic [ADDR_BITS:0] local_used;
        logic commit;
        assign fifo_used[lane]=USED_BITS'(local_used);
        assign commit=partial_count[lane]==3||in_last[lane];
        always_comb begin
            assembled[lane]=partial[lane];
            assembled[lane][8*partial_count[lane]+:8]=in_byte[lane];
        end
        assign in_ready[lane]=!rst&&!abort&&active&&!lane_last[lane]&&
            local_used<(ADDR_BITS+1)'(WORD_DEPTH)&&(!commit||fifo_in_ready[lane]);
        assign fifo_push[lane]=in_valid[lane]&&in_ready[lane]&&commit;
        p4v2_scaled_sync_fifo #(
            .WIDTH(36), .DEPTH(WORD_DEPTH), .CAPTURE_BYPASS_EARLY(lane == 2)
        ) fifo (
            .clk,.rst,.flush(clear),.in_valid(fifo_push[lane]),.in_ready(fifo_in_ready[lane]),
            .in_data({in_last[lane],({1'b0,partial_count[lane]}+3'd1),assembled[lane]}),
            .out_valid(fifo_valid[lane]),.out_ready(fifo_ready[lane]),.out_data(fifo_data[lane]),.used(local_used));
        assign {join_last[lane],join_count[lane],join_data[lane]}=fifo_data[lane];
        always_ff @(posedge clk) begin
            if(clear)begin partial[lane]<=0;partial_count[lane]<=0;lane_last[lane]<=0;end
            else if(in_valid[lane]&&in_ready[lane])begin
                if(commit)begin partial[lane]<=0;partial_count[lane]<=0;end
                else begin partial[lane]<=assembled[lane];partial_count[lane]<=partial_count[lane]+1'b1;end
                if(in_last[lane])lane_last[lane]<=1;
            end
        end
    end
    ordered_nal_word_join joiner (
        .clk,.reset(clear),.in_valid(fifo_valid),.in_ready(fifo_ready),.in_data(join_data),
        .in_count(join_count),.in_last(join_last),.out_valid(join_valid),.out_ready(out_ready&&active&&!abort),
        .out_data,.out_count,.out_last,.fault(join_fault));
    always_ff @(posedge clk) begin
        if(rst)begin active<=0;picture_done<=0;end
        else begin
            picture_done<=0;
            if(abort)active<=0;
            else if(start_valid&&start_ready)active<=1;
            else if(out_valid&&out_ready&&out_last)begin active<=0;picture_done<=1;end
        end
    end
endmodule
