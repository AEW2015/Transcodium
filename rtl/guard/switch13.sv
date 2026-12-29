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

    split_core13 #(.EARLY_REJECT(EARLY_REJECT),.NO_GLOBAL(NO_GLOBAL)) core(.compensate,.pred_cmd,.pred_done_word,.pred_pixels,.override_previous,.fallback_mv,.wide,.fault,.far_count,.clk,.reset,.start(launch),.cap1600,.has_previous,.global_mv,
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
