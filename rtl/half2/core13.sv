`timescale 1ns/1ps
// 320x240, 30 pictures per GOP. Input raster I420 in 16-byte groups.
// Interleaved prediction comes directly from the motion engine. The
// packetizer holds its last beat until the receiver accepts it.
module core13(
 input wire clk,hard_reset,start,
 input wire [13:0] cap34,
 output wire [20:0] rolling,
 output wire [31:0] backlog,
 output wire [19:0] room30,
 output logic bypassed,
 output wire [13:0] seed,
`ifdef SWITCH13
 output wire wide,
 output wire [8:0] far_count,
`endif
 input wire input_valid,
 input wire [127:0] input_data,
 output wire input_ready,
 output wire ready,done,
 output logic fault,
 output wire out_valid,out_first,out_last,out_abort,out_key,
 output wire [7:0] out_data,
 input wire out_ready,
 output wire [15:0] out_length,
 output wire [4:0] frame_no,
 output wire [18:0] queued,
 output wire [13:0] balance,
 output wire [12:0] map_bits,
 output wire [3:0] passes,
 output wire mv_write,
 output wire [8:0] mv_addr,
 output wire [14:0] mv_data,
 output wire recon_valid,
 output wire [13:0] recon_addr,
 output wire [127:0] recon_data,
 output wire [3:0] phase
);
 localparam [3:0] IDLE=0,LOAD=1,BEGIN_MOTION=2,SEARCH=3,PREDICT=4,FEED=5,
   ENCODE=6,RETURN=7,FINISH=8,STOP=9,GLOBAL=10;
 // One idle cycle at session boundaries. Only a hard reset clears
 // the rolling ledger. Hold ready low until both reset domains release.
 (* syn_preserve=1 *) logic reset=1'b1;
 logic history_reset13=1'b1;
 always_ff @(posedge clk)begin
    reset<=hard_reset||(done&&frame_no==30);
    history_reset13<=hard_reset;
 end
 localparam [3:0] FALLBACK=11;
 logic [3:0] state;
 assign phase=state;
 assign ready=state==IDLE&&!reset&&!hard_reset;
 assign done=state==FINISH;
 logic [12:0] offset;
 wire [13:0] global_mv;
 assign seed=global_mv;
 wire survey=state==GLOBAL;
 wire g_valid,g_accept,g_done;
 wire [1:0] g_kind,g_plane;
 wire signed [9:0] gx,gy;
 wire store_ready;
 wire loading=state==LOAD;
 assign input_ready=loading;
 wire writing=state==RETURN;
 wire [1:0] search_kind,search_plane,pred_plane;
 wire signed [9:0] search_x,search_y,pred_x,pred_y,src_x,src_y;
 wire src_visible;
 wire [167:0] rsp_data;
 wire req_ready,rsp_valid;
 wire sr,pr,sa,pa;
 wire mv_ready,mv_valid,search_done,pred_done;
 wire motion_room33;
 localparam [3:0] DECISION33=12;
 wire valid33,cut33,repeat33;
 wire [13:0] offer33;
 wire [2:0] target33;
 wire [20:0] fine33,jump33;
 wire [11:0] available33;
 logic refresh33,copy33;
 logic [13:0] limit33;
 logic [2:0] bank33;
 logic [4:0] since33;
 wire allow_motion=motion_room33 && !copy33;
 wire decide33=state==DECISION33 && valid33;
 wire lean34;
 wire [20:0] vertical37, coarse37;
 logic texture37, spatial37, directional37, reserve37;
 // Registered while chroma is arriving. Counters are luma only.
 always_ff @(posedge clk) begin
    texture37 <= fine33>=40960 || (fine33>=19200 && fine33<24576);
    spatial37 <= {1'b0,coarse37}>={fine33,1'b0};
    directional37 <= vertical37>fine33;
    reserve37 <= texture37 && spatial37 && directional37;
 end
 wire select37=frame_no==0 && !short34 && reserve37 && offer33>1792;
 gradient34 scene34(.clk,.clear(reset||state==IDLE),
   .accept(input_valid&&input_ready&&frame_no==0&&offset<4800),
   .pixels(input_data),.vertical37,.coarse37,.compact_key(lean34));
 localparam logic [13:0] key34=960;

 // Only the opening key can change this decision. The final 2,400
 // chroma words provide ample time for the gradient pipeline.
 // A low fine-gradient total indicates a smooth source even when
 // the ratio is large. Require mean adjacent contrast >= 4 codes.
 // fine33 is complete two cycles after the last accepted luma word.
 logic textured34;
 always_ff @(posedge clk)textured34<=fine33>=21'd19200;
 wire short34=frame_no==0&&lean34&&textured34;
 logic texture38;
 always_ff @(posedge clk)begin
    if(reset)texture38<=0;
    else if(decide33 && frame_no==0)texture38<=textured34;
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset && decide33 && frame_no==0)
    assert(textured34==(fine33>=21'd19200));
`endif
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset&&decide33&&frame_no==0)
   $fdisplay(32'h80000002,"K37 %0d %0d %0d %0d %0d",fine33,coarse37,vertical37,short34,select37);
`endif
 exposure32 light33(.clk,.clear(reset),.accept(input_valid && input_ready),
    .pixels(input_data),.frame_no,.room30(room30[18:0]),.balance,.credit(14'd2100),
    .threshold(6'd16),.noise(6'd0),.asymmetric(1'b0),
    .rise32(12'd432),.fall32(12'd1024),.end32(12'd368),.shine32(12'd0),
    .sparse32(21'd16384),.detail32(21'd4096),.lowq32(2'd3),.copy32(1'b1),
    .valid(valid33),.refresh24(cut33),.key_limit(offer33),.bank32(target33),
    .fine32(fine33),.repeat32(repeat33),.sad(),.jump(jump33),.available(available33));
 // Only motion history uses intra-relative time. Channel, rolling window,
 // and RDO phase remain tied to the absolute input picture index.
 always_ff @(posedge clk)begin
    if(reset||state==IDLE)begin
       refresh33<=0;copy33<=0;limit33<=2100;bank33<=2;
    end else if(decide33)begin
       refresh33<=cut33;copy33<=repeat33;limit33<=short34 ? key34 : select37 ? 14'd1792 : offer33;bank33<=target33;
    end
    if(reset)since33<=0;
    else if(decide33)since33<=cut33||frame_no==0 ? 0 : since33+1'b1;
 end
`ifdef TRACE33
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset && decide33)begin
    assert(!cut33 || (frame_no!=0 && offer33>=350 && 30*offer33<=room30));
    assert(!repeat33 || (!cut33 && frame_no!=0 && jump33==0));
    $fdisplay(32'h80000002,"L33 %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d",
      frame_no,balance,queued,rolling,backlog,room30,jump33,fine33,available33,cut33,repeat33,offer33,target33,since33);
 end
`endif
`endif
 wire est_valid,est_write;
 wire [8:0] est_addr;
 wire [14:0] est_data;
 wire [12:0] est_bits;
 wire [3:0] est_passes;
 logic [8:0] fallback_addr;
 logic [13:0] fallback_mv;
 logic override_previous;
 wire bypass=state==FALLBACK;
 assign mv_valid=bypass||est_valid;
 assign mv_write=bypass?mv_ready:est_write;
 assign mv_addr=bypass?fallback_addr:est_addr;
 assign mv_data=bypass?{1'b1,fallback_mv}:est_data;
 assign map_bits=bypassed?0:est_bits;
 assign passes=bypassed?0:est_passes;
 always_ff @(posedge clk)begin
    if(reset || refresh33)begin
       bypassed<=0;override_previous<=0;fallback_addr<=0;fallback_mv<=0;
    end else begin
       if(state==BEGIN_MOTION)begin
          fallback_addr<=0;bypassed<=!allow_motion;
          if(!allow_motion)begin override_previous<=1;fallback_mv<=global_mv;end
       end
       if(bypass&&mv_ready)fallback_addr<=fallback_addr+1'b1;
       if(search_done)override_previous<=0;
    end
 end
 wire search=state==SEARCH;
 wire predict=state==PREDICT;
 wire feed=state==FEED;
 // After the map has been selected, writer13 waits for the prediction
 // packer between successive writes. No pixel requests from search then.
 wire compensate=(search&&mv_valid)||predict||bypass;
 wire [12:0] pred_addr;
 wire [255:0] ref_y;
 wire [127:0] ref_color;
 wire ref_load;
 assign global_mv=0;
 assign g_done=1;
 assign g_valid=0;
 assign g_accept=0;
 assign g_kind=0;
 assign g_plane=0;
 assign gx=0;
 assign gy=0;
`ifdef SWITCH13
 wire gate_error;
 // Keep reset distribution local. After session reset the tile always
 // loads the complete source before motion can begin.
 (* syn_preserve=1 *) logic search_reset=1'b1;
 (* syn_preserve=1 *) logic predict_reset=1'b1;
 always_ff @(posedge clk)begin
    search_reset<=reset || refresh33;
    predict_reset<=reset || refresh33;
 end
 wire [5:0] pred_cmd;
 wire pred_done_word;
 wire [31:0] pred_pixels;
 wire found34,finished34,request34,grant34;
 wire [8:0] cell34;
 wire [13:0] aim34,read34;
 wire [127:0] returned34;
 wire rotor34=state==BEGIN_MOTION;
 wire still34=state==DECISION33&&valid33&&(frame_no==0||cut33);
 wire signed [5:0] sparse_x35,sparse_y35;
 wire [13:0] sparse_sad35;
 wire [5:0] speed35=(sparse_x35[5]?-sparse_x35:sparse_x35)+(sparse_y35[5]?-sparse_y35:sparse_y35);
 wire usable35=speed35<=31&&sparse_sad35<=14'd16320;
 // A cut primes a complete raw frame. Preserve conventional motion for
 // delay37 searches after it, then allow guidance from the new chain.
 // A second cut locks out the raw guide for the remainder of this GOP.
 localparam [1:0] delay37=2'd0;
 logic seen37,lock37;
 logic [1:0] pending37;
 wire broken35=lock37||(|pending37);
 always_ff @(posedge clk)begin
    if(reset)begin seen37<=0;lock37<=0;pending37<=0;end
    else if(decide33 && cut33)begin
        pending37<=delay37;lock37<=seen37;seen37<=1;
    end else if(state==SEARCH&&search_done&&pending37!=0)
        pending37<=pending37-1'b1;
 end
 assign aim34={sparse_sad35<=14'd256,usable35&&!broken35,sparse_y35,sparse_x35};
 sparse35 guide(.clk,.reset,.start(rotor34||still34),.cold(still34||!allow_motion),
      .request(request34),.grant(grant34),.address(read34),.word(returned34),
      .found(found34),.cell_id(cell34),.dx(sparse_x35),.dy(sparse_y35),.sad(sparse_sad35),.finished(finished34));
`ifndef SYNTHESIS
 reg [20:0] delay35;
 always_ff @(posedge clk)if(!reset)begin
   if(rotor34||still34)delay35<=0;
   else if(!finished34)delay35<=delay35+1'b1;
   if(found34&&cell34==299)$fdisplay(32'h80000002,"source35 %0d",delay35+1'b1);
 end
`endif
 switch13 #(.EARLY_REJECT(1),.NO_GLOBAL(1)) estimator(.found34,.finished34,.cell34,.aim34,.wide,.compensate,.pred_cmd,.pred_done_word,.pred_pixels,.far_count,.fault(gate_error),
`else
 wire gate_error=1'b0;
 motion13 #(.EARLY_REJECT(1)) estimator(
`endif
    .clk,.reset(search_reset),.start(state==BEGIN_MOTION&&allow_motion),.override_previous,.fallback_mv,
    .cap1600(1'b1),.has_previous(since33>1),.global_mv,.busy(),.done(search_done),
    .req_valid(sr),.req_ready(1'b1),
    .req_kind(search_kind),.req_plane(search_plane),.req_x(search_x),.req_y(search_y),
    .src_x,.src_y,.src_visible,.rsp_valid(search&&!compensate&&rsp_valid),
    .rsp_ready(sa),.rsp_data,.mv_ready,.mv_valid(est_valid),.mv_write(est_write),
    .mv_addr(est_addr),.mv_data(est_data),.map_bits(est_bits),.passes(est_passes));
 predict13 generator(.clk,.pred_cmd,.pred_done_word,.pred_pixels,.reset(predict_reset),.mv_valid,.mv_ready,.mv_addr,.mv_data,
    .req_valid(pr),.req_ready(!search_done),.req_plane(pred_plane),
    .req_x(pred_x),.req_y(pred_y),.rsp_valid(compensate&&rsp_valid),.rsp_ready(pa),
    .rsp_data(rsp_data[127:0]),.ref_load,.ref_addr(pred_addr),.ref_y,.ref_color,.done(pred_done));
 // One request every four accepted tile beats. Advance incoming byte
 // group only when the last 32-bit lane has been read.
 logic [1:0] plane,lane;
 logic [4:0] group_x;
 logic [7:0] line_no;
 logic fetched;
 wire tile_ready_in;
 wire filtered_last33,filtered_valid33,encoder_ready33;
 wire [31:0] raster33;
 localparam [3:0] FLUSH33=13;
 wire advance=tile_ready_in&&lane==3;
 localparam [3:0] REFINE42=14;
 wire refine42=state==REFINE42;
 wire req42,end42,read42,load42,update42;
 wire [1:0] kind42,plane42;
 wire signed [9:0] x42,y42,sx42,sy42;
 wire [8:0] cell42; wire [13:0] shift42;
 wire [12:0] address42; wire [255:0] pixels42;wire [127:0] color42;
 wire req_valid=refine42?req42:survey?g_valid:feed?!fetched:compensate?pr:search&&sr;
 wire rsp_ready=refine42?1'b1:survey?g_accept:feed?advance:compensate?pa:search&&sa;
 wire [1:0] req_kind=refine42?kind42:survey?g_kind:feed?{1'b0,copy33}:compensate?1:search_kind;
 wire [1:0] req_plane=refine42?plane42:survey?g_plane:feed?plane:compensate?pred_plane:search_plane;
 wire signed [9:0] req_x=refine42?x42:survey?gx:feed?{1'b0,group_x,4'b0}:compensate?pred_x:search_x;
 wire signed [9:0] req_y=refine42?y42:survey?gy:feed?{2'b0,line_no}:compensate?pred_y:search_y;
 pair_store33 pixels(.clk,.reset,.direct(request34),.direct_ready(grant34),.direct_addr(read34),.direct_data(returned34),
    .load_valid(loading?input_valid:recon_valid),.load_ready(store_ready),
    .load_addr(loading?{1'b0,offset}:recon_addr),.load_data(loading?input_data:recon_data),
    .req_valid,.req_ready,.req_kind,.req_plane,.req_x,.req_y,
    .src_x(refine42?sx42:src_x),.src_y(refine42?sy42:src_y),.src_visible(refine42||src_visible),
    .rsp_valid,.rsp_ready,.rsp_data);
 wire dump,returned;
 wire [12:0] dump_addr;
 wire [255:0] dump_y;
 wire [127:0] dump_uv;
 engine42 refine(
    .clk,.reset,.start(predict&&pred_done&&!bypassed),
    .mv_write,.mv_addr,.mv_data(mv_data[13:0]),.req_valid(req42),.req_ready,
    .req_kind(kind42),.req_plane(plane42),.req_x(x42),.req_y(y42),.src_x(sx42),.src_y(sy42),
    .rsp_valid(refine42&&rsp_valid),.rsp_data,.dump(read42),.dump_y,
    .load(load42),.write_mv(update42),.cell_write(cell42),.new_mv(shift42),
    .ref_addr(address42),.ref_y(pixels42),.ref_uv(color42),.done(end42));
 wire tile_valid,tile_ready,tile_last,tile_error,tile_key,violated;
 wire [7:0] tile_data,base_q;
 wire commit=tile_valid&&tile_ready&&tile_last;
 return13 feedback(.clk,.reset,.start(commit),.dump,.dump_addr,.dump_y,.dump_uv,
    .load_valid(recon_valid),.load_ready(store_ready),.load_addr(recon_addr),
    .load_data(recon_data),.done(returned));
 wire in_last=offset==7199&&lane==3;
 // Tile release can trail the final input by one cycle. A read
 // takes at least three cycles to reach the tile.
 (* syn_preserve=1 *) logic tile_reset=1'b1;
 always_ff @(posedge clk)tile_reset<=reset||state==IDLE||loading||state==DECISION33;
 // Cost is stable after traceback, before the first raster word.
 // Retain both decisions through the remainder of this GOP.
 logic first32,sparse32,quiet32;
 logic map1_34,both34;
 wire heavy34=!bypassed&&map_bits>=13'd1280;
 always_ff @(posedge clk)begin
    if(reset||refresh33)begin map1_34<=0;both34<=0;end
    else if(predict&&pred_done)begin
        if(frame_no==1)map1_34<=heavy34;
        if(frame_no==2)both34<=map1_34&&heavy34;
    end
 end
 wire small32=map_bits<13'd640;
 always_ff @(posedge clk)begin
    if(reset || refresh33)begin quiet32<=0;first32<=0;sparse32<=0;end
    else if(predict && pred_done)begin
       quiet32<=!bypassed && map_bits<13'd384;
       if(frame_no==1)begin first32<=small32;sparse32<=0;end
       if(frame_no==2)sparse32<=first32 && map_bits<13'd768;
    end
 end
 // Only the committed motion model is needed now. Backpressure also
 // covers the line store's bottom flush and the six arithmetic stages.
 mild32 filter33(.clk,.reset(tile_reset),.in_key(frame_no==0||refresh33),
    .in_valid(feed&&rsp_valid),.in_last,.in_data(rsp_data[32*lane+:32]),.in_ready(tile_ready_in),
    .out_ready(encoder_ready33),.out_last(filtered_last33),
    .out_valid(filtered_valid33),.out_data(raster33));
 av2_i420_tile encoder(.texture38,.cap34,.load34(loading),.refresh33,.quiet32,.sparse32,.both34,.clk,.reset(tile_reset),.session(reset),
    .dump(dump||read42),.dump_y,.dump_uv,.filter_wr(),.filter_idx(),.filter_values(),
    .key_bank(bank33),.inter_bank(3'd4),.adaptive_q(2'd2),.signaled_q(base_q),
    .ref_load(ref_load||load42),.ref_addr(refine42?address42:writing?dump_addr:pred_addr),
    .ref_y(load42?pixels42:ref_y),.ref_color(load42?color42:ref_color),
    .rec_valid(),.rec_uv_valid(),.rec_ord(),.rec_col(),.rec_row(),.rec_pair(),.rec_color(),
    .mv_write(mv_write||update42),.mv_addr({1'b0,update42?cell42:mv_addr}),
    .mv_data(update42?{1'b0,shift42}:mv_data),.fx_reset(1'b1),.fx_active(1'b0),
    .fx_first(1'b0),.fx_x(2'd0),.fx_y(2'd0),.fx_samples(72'd0),.fx_valid(),.fx_pixels(),
    .history_clear(history_reset13),.history_load(1'b0),.history_bytes(16'd0),
    .room9(room30),.backlog9(backlog),.rolling9(rolling),
    .slots(5'd6),.motion_cap(14'd1600),.scale_reserve(1'b0),.allow_motion(motion_room33),.minimum(),.key_measure(),
    .rate(14'd10500),.key_limit(limit33),.allocation(2'd0),
    .queued,.balance,.frame_no,.violated,.price_used(),.committed_bytes(),
    .in_valid(filtered_valid33),.in_last(filtered_last33),.in_data(raster33),.in_ready(encoder_ready33),
    .tile_valid,.tile_last,.tile_key,.tile_error,.tile_data,.tile_ready);
 av2_packet packet(.clk,.reset,.base_q,.tile_valid,.tile_last,.tile_error,.tile_key,.tile_data,
    .tile_ready,.out_valid,.out_first,.out_last,.out_abort,.out_key,.out_data,.out_ready,.out_length);
 logic drained,copied;
 wire emitted=out_valid&&out_ready&&out_last;
 always_ff @(posedge clk)begin
   if(reset)begin state<=IDLE;fault<=0;drained<=0;copied<=0;end
   else begin
     if(emitted)drained<=1;
     if(returned)copied<=1;
     if(gate_error||violated||tile_error||(out_valid&&out_abort))fault<=1;
     case(state)
       IDLE:if(start)begin
          state<=LOAD;offset<=0;drained<=0;copied<=0;
          plane<=0;lane<=0;line_no<=0;group_x<=0;fetched<=0;
       end
       LOAD:if(input_valid&&input_ready)begin
          if(offset==7199)begin
             offset<=0;state<=DECISION33;
          end else offset<=offset+1'b1;
       end
       GLOBAL:if(g_done)state<=BEGIN_MOTION;
       DECISION33:if(valid33)state<=frame_no==0||cut33 ? FEED : BEGIN_MOTION;
       BEGIN_MOTION:begin
          if(!allow_motion)state<=FALLBACK;
          else state<=SEARCH;
       end
       FALLBACK:if(fallback_addr==319&&mv_write)state<=PREDICT;
       SEARCH:if(search_done)state<=PREDICT;
       PREDICT:if(pred_done)state<=bypassed?FEED:REFINE42;
       REFINE42:if(end42)state<=FEED;
       FEED:begin
          if(req_valid&&req_ready)begin
             if(group_x==(plane==0?19:9))begin
                group_x<=0;
                if(line_no==(plane==0?239:119))begin
                    line_no<=0;
                    if(plane==2)fetched<=1;
                    else plane<=plane+1'b1;
                end else line_no<=line_no+1'b1;
             end else group_x<=group_x+1'b1;
          end
          if(rsp_valid&&tile_ready_in)begin
             lane<=lane+1'b1;
             if(lane==3)offset<=offset+1'b1;
             if(in_last)state<=FLUSH33;
          end
       end
       FLUSH33:if(encoder_ready33&&filtered_valid33&&filtered_last33)state<=ENCODE;
       ENCODE:if(commit)state<=RETURN;
       RETURN:if((returned||copied)&&(drained||emitted))state<=FINISH;
       FINISH:state<=frame_no==30?STOP:IDLE;
       default:state<=STOP;
     endcase
   end
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)begin
    if(compensate)assert(!sr);
    if(refine42)assert(!request34&&!mv_write&&!recon_valid&&!ref_load&&!dump);
    if(load42||read42)assert(refine42);
    if(ref_load)assert(compensate);
    if(recon_valid)assert(writing&&store_ready);
    if(commit)assert(state==ENCODE);
    if(encoder_ready33&&filtered_valid33&&filtered_last33)assert(state==FLUSH33);
    if(start)assert(ready);
    if(!hard_reset && loading)assert(store_ready);
    if(!hard_reset && feed && rsp_valid)assert(!tile_reset);
 end
`endif
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)begin
    if(search_reset||predict_reset)begin
       assert(!search&&!compensate&&state!=BEGIN_MOTION);
    end else begin
       if(sr)assert(search&&!compensate&&req_ready);
       if(pr)assert((compensate&&req_ready)==!search_done);
       if((search||compensate)&&rsp_valid)assert(compensate?pa:sa);
       if(search||compensate)assert(!loading&&!recon_valid&&!feed&&!survey);
    end
 end
`endif
endmodule

// 320x240 planar I420, packed without any coded-height padding.
// Accept the low byte in each 128-bit word. Metadata accompanies word zero.
// Start the first picture on any clock after clear. clear aborts pending output.
// valid pulses five clocks after word 7199. Continuous pictures are supported.
module exposure32 #(parameter integer MOTION=0)(
    input wire clk,clear,accept,
    // Configuration held from clear through all pictures.
    input wire [11:0] rise32,fall32,end32,shine32,
    input wire [20:0] sparse32,detail32,
    input wire [1:0] lowq32,
    input wire copy32,
    output logic [20:0] fine32,
    output logic [2:0] bank32,
    output logic repeat32,
    input wire [127:0] pixels,
    input wire [4:0] frame_no,
    input wire [18:0] room30,       // available channel bytes times 30
    input wire [5:0] noise,
    output wire [20:0] sad,
    input wire [13:0] balance,credit,
    input wire [5:0] threshold,     // units of 4800, 0 disables normal mode
    input wire asymmetric,          // fixed 16 Y and (8 UV or 32 Y)
    output logic valid,refresh24,
    output logic [13:0] key_limit,
    output logic [20:0] jump,
    output logic [11:0] available
);
    logic [12:0] word_no;
    wire first=accept && word_no==0;
    wire last=word_no==7199;
    wire border=accept && (last || word_no==4799 || word_no==5999);
    wire chroma=word_no>=4800;

    // Convert 30x room to bytes, using a serial /30 in parallel with load.
    // In this profile room never exceeds 63000 and credit is 0..2100.
    logic [15:0] shift;
    logic [4:0] rem;
    logic [4:0] cycles;
    wire [5:0] next_rem={rem,shift[15]};
    wire [5:0] reduced=next_rem-6'd30;
    wire take=next_rem>=30;
    logic [11:0] cap,room,limit;
    logic [4:0] tail;
    logic [13:0] left,reserve,need;
    logic can_mid,ok;
    logic [5:0] scale;
    logic [18:0] cutoff;
    logic asym,asym_hold,active;

    always_ff @(posedge clk) begin
        if(clear)begin
            cycles<=0;
            ok<=0;
        end else if(first)begin
            shift<=room30[15:0];
            rem<=0;
            cycles<=21;
            cap<=credit>2100 ? 12'd2100 : credit[11:0];
            left<=balance;
            tail<=5'd29-frame_no;
            can_mid<=frame_no!=0 && frame_no<30 && room30<=63000;
            asym_hold<=asymmetric;
            scale<=threshold;
        end else if(cycles!=0) begin
            cycles<=cycles-1'b1;
            if(cycles>5) begin
                rem<=take ? reduced[4:0] : next_rem[4:0];
                shift<={shift[14:0],take};
            end
            if(cycles==5)begin
                room<=shift[11:0];
                reserve<={1'b0,tail,8'b0}-{4'b0,tail,5'b0}; // 224 * tail
                // 4800 = 4096 + 512 + 128 + 64
                cutoff<={1'b0,scale,12'b0}+{4'b0,scale,9'b0}+
                        {6'b0,scale,7'b0}+{7'b0,scale,6'b0};
            end
            if(cycles==4)limit<=room<cap ? room : cap;
            if(cycles==3)need<=left>reserve ? left-reserve : 14'b0;
            if(cycles==2 && need<{2'd0,limit})limit<=need[11:0];
            if(cycles==2)begin
                ok<=can_mid && limit>=350 && need>=350;
                active<=scale!=0;
                asym<=asym_hold;
            end
        end
    end

    // Single accumulator and rotating sums for the corresponding plane one
    // frame earlier. Max Y sum 1224000. Max unscaled chroma sum 306000.
    logic [20:0] total,prev_y,prev_u,prev_v;
    wire [20:0] sum=total+{13'd0,pixels[7:0]};
    logic [20:0] sample,prior;
    logic signed [21:0] delta;
    logic [20:0] magnitude,peak;
    wire [21:0] abs_delta=delta[21] ? -delta : delta;
    logic [3:0] event_pipe,uv_pipe,last_pipe;
    logic decision,y16,y32,uv8;
    wire [20:0] winner=magnitude>peak ? magnitude : peak;
    // MOTION=1 supports mode 4 in the driver. Delay writes by one beat
    // to avoid simultaneous read and write at the same store address.
    wire active_motion;
    if(MOTION!=0) begin: active_sad
        logic [7:0] hist[0:4799];
        logic [12:0] addr;
        logic [7:0] a,b;
        logic read_ok,y0,write_ok;
        logic [20:0] total_abs,held;
        logic hot;
        always_ff @(posedge clk)if(accept && last)begin
            held<=total_abs;hot<=total_abs>={2'b0,noise_cut};
        end
        logic [18:0] noise_cut;
        wire [7:0] diff=a>b ? a-b : b-a;
        always_ff @(posedge clk)begin
            if(clear)begin
                write_ok<=0;
                total_abs<=0;
            end else begin
                if(first)begin
                    read_ok<=frame_no!=0;
                    noise_cut<=19'(noise)*19'd4800;
                end
                write_ok<=accept && !chroma;
                if(accept && !chroma)begin
                    b<=hist[word_no];a<=pixels[7:0];addr<=word_no;
                    y0<=word_no==0;
                end
                if(write_ok)begin
                    hist[addr]<=a;
                    total_abs<=(y0?21'b0:total_abs)+{13'b0,(read_ok?diff:a)};
                end
            end
        end
        assign sad=held;
        assign active_motion=hot;
    end else begin
        assign sad=0;
        assign active_motion=1;
    end
    // Reuse the Y sign and all three previous-frame totals. A single
    // difference accumulator scans the middle pair of each luma word.
    wire [7:0] x0=pixels[63:56], x1=pixels[71:64];
    wire [7:0] diff32=x0>x1 ? x0-x1 : x1-x0;
    logic [20:0] fine,previous32;
    logic [12:0] bright;
    logic [4:0] frame_hold;
    logic falling32,late32,large32,sparse_ok32,flat32;
    logic [11:0] phase32,quota32;
    logic [2:0] target32;
    logic [20:0] lumasum32;
    logic illumination32,clipped32;
    wire enough;
    // Detect duplicate cadence from the three sampled means and the
    // texture sum. Sticky events are confined to the present GOP.
    logic cadence33,change33;
    localparam [11:0] offer_dense33=12'd0;
    wire same33=frame_hold!=0 && jump==0 && previous32==fine32;
    wire dense33=!sparse_ok32 && cadence33 && offer_dense33!=0;
    wire eligible32=ok && enough && (sparse_ok32 || dense33) && available>=350;
    always_ff @(posedge clk)begin
        if(clear)begin cadence33<=0;change33<=0;end
        else if(decision)begin
            if(same33)cadence33<=1;
            if(frame_hold!=0 && jump>=38400)change33<=1;
        end
    end
    always_ff @(posedge clk)begin
        if(clear)begin
            fine<=0;previous32<=0;bright<=0;
            repeat32<=0;bank32<=2;
        end else begin
            if(first)frame_hold<=frame_no;
            if(accept && !chroma)begin
                fine<=(word_no==0 ? 21'b0 : fine)+{13'b0,diff32};
                bright<=(word_no==0 ? 13'b0 : bright)+{12'b0,pixels[7:0]>=8'd216};
                if(word_no==4799)lumasum32<=sum;
            end
            if(event_pipe[1] && !uv_pipe[1])begin
                falling32<=delta[21];
                large32<=fine>=detail32;
                sparse_ok32<=sparse32==0 || fine<sparse32;
                late32<=frame_hold>=24;
                flat32<=fine<4096;
                illumination32<=lumasum32>=921600;
                clipped32<=bright>=2400;
                fine32<=fine;
            end
            if(event_pipe[2] && !uv_pipe[2])begin
                phase32<=shine32!=0 && (illumination32||clipped32) ? shine32 :
                         falling32 && large32 ? fall32 : rise32;
                target32<=(lowq32[0] && flat32) || (lowq32[1] && falling32) ? 3'd0 : 3'd2;
            end
            if(event_pipe[2] && uv_pipe[2])
                quota32<=dense33 ? offer_dense33 : late32 && end32!=0 && end32<phase32 ? end32 : phase32;
            if(decision)begin
                bank32<=eligible32 ? target32 : 3'd2;
                repeat32<=copy32 && ((late32 && refresh24) || (!sparse_ok32 && change33)) && !eligible32 && same33;
                previous32<=fine32;
            end
        end
    end
    assign enough=asym ? (y16 && (y32 || uv8)) : (active && jump>={2'b0,cutoff});
    always_ff @(posedge clk)begin
        if(clear)begin
            word_no<=0;
            total<=0;
            prev_y<=0;
            prev_u<=0;
            prev_v<=0;
            event_pipe<=0;
            last_pipe<=0;
            uv_pipe<=0;
            valid<=0;
            decision<=0;
            refresh24<=0;
            key_limit<=2100;
            jump<=0;
            available<=0;
        end else begin
            event_pipe<={event_pipe[2:0],border};
            uv_pipe<={uv_pipe[2:0],chroma};
            last_pipe<={last_pipe[2:0],accept && last};
            if(accept)begin
                word_no<=last ? 0 : word_no+1'b1;
                total<=border ? 0 : sum;
                if(border)begin
                    sample<=chroma ? {sum[18:0],2'b0} : sum;
                    prior<=prev_y;
                    prev_y<=prev_u;
                    prev_u<=prev_v;
                    prev_v<=chroma ? {sum[18:0],2'b0} : sum;
                end
            end
            if(event_pipe[0])delta<=$signed({1'b0,sample})-$signed({1'b0,prior});
            if(event_pipe[1])magnitude<=abs_delta[20:0];
            if(event_pipe[2])begin
                peak<=uv_pipe[2] ? winner : magnitude;
                if(!uv_pipe[2])begin
                    y16<=magnitude>=76800;
                    y32<=magnitude>=153600;
                    uv8<=0;
                end else if(magnitude>=38400)uv8<=1;
            end
            if(last_pipe[3])begin
                jump<=peak;
                available<=limit<quota32 ? limit : quota32;
            end
            decision<=last_pipe[3];
            valid<=decision;
            if(decision)begin
                refresh24<=eligible32 && active_motion;
                key_limit<=eligible32 && active_motion ? {2'b0,available} : 14'd2100;
            end
        end
    end
endmodule

// Raster input to av2_i420_tile. 320x240 I420, little-endian four bytes/beat.
// in_key is sampled at the first accepted beat, including refresh keys.
// A synchronous reset discards even partially drained frames.
// The default bottom edge reuses a RAM read port instead of adding a third RAM.
module mild32 #(parameter bit FAST_BOTTOM = 0) (
    input wire clk, reset,
    input wire in_valid, in_key, in_last,
    input wire [31:0] in_data,
    output wire in_ready,
    output logic out_valid, out_last,
    output logic [31:0] out_data,
    input wire out_ready
);
    logic first, filtering, sub;
    logic [6:0] x;
    logic [7:0] y;
    logic [2:0] slot;
    wire step = !out_valid || out_ready;
    wire drain = y>=240;
    wire key_y = first ? in_key : filtering;
    assign in_ready = step && !drain && !reset;
    wire accept = in_valid && in_ready;
    wire push = accept && key_y;
    wire passthrough = accept && !key_y;
    wire lower_fetch = drain && !FAST_BOTTOM && !sub;
    wire advance = push || (step && drain && !lower_fetch);
    wire issue = advance && y>=4;

    // Five physical slots (four rows + one spare) leave read/write
    // addresses distinct even at a row wrap. All RAM contents are unreset.
    // Parallel decoding keeps address generation to one slot lookup and
    // a column add. The last physical row occupies slot four.
    logic [8:0] base, middle, up;
    always_comb case(slot)
        0: begin base=  0; middle= 80; up=160; end
        1: begin base= 80; middle=160; up=240; end
        2: begin base=160; middle=240; up=320; end
        3: begin base=240; middle=320; up=  0; end
        default: begin base=320; middle=0; up=80; end
    endcase
    wire [8:0] column = {2'b0,x};
    wire [8:0] read_addr = (lower_fetch ? 9'd320 : middle)+column;
    wire [8:0] write_addr = base+column;
    wire [8:0] up_addr = (y<=8 ? 9'd0 : up)+column;
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] centers[0:511];
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] history[0:511];
    logic [31:0] cq, uq;
    logic [8:0] delayed_addr;
    logic response, cooked, topzero, at_left, at_right, endbit;
    logic [31:0] data;
    always_ff @(posedge clk) begin
        if(push) centers[write_addr] <= in_data;
        if(issue || (step && lower_fetch)) cq <= centers[read_addr];
        if(issue && y!=4) uq <= history[up_addr];
        if(step && response && cooked) history[delayed_addr] <= cq;
    end
    wire [31:0] south;
    if (FAST_BOTTOM) begin : fast
        (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] lastrow[0:79];
        logic [31:0] bq;
        always_ff @(posedge clk) begin
            if(push && y==239) lastrow[x]<=in_data;
            if(drain && issue) bq<=lastrow[x];
        end
        logic bottom;
        always_ff @(posedge clk) if(step) bottom<=drain;
        assign south=bottom ? bq : data;
    end else begin : compact
        // During drain, data samples the immediately preceding last-row read.
        assign south=data;
    end
    always_ff @(posedge clk) begin
        if(reset) begin
            x<=0; y<=0; slot<=0; sub<=0;
            first<=1; filtering<=0; response<=0; cooked<=0;
        end else if(step) begin
            response<=issue || passthrough;
            cooked<=issue;
            if(accept) begin
                first<=in_last;
                if(first) filtering<=in_key;
            end
            sub<=lower_fetch;
            if(advance) begin
                x<=x==79 ? 0 : x+1'b1;
                if(x==79) begin
                    y<=y==243 ? 0 : y+1'b1;
                    slot<=slot==4 ? 0 : slot+1'b1;
                    if(y==243) begin
                        filtering<=0; slot<=0;
                    end
                end
            end
            topzero<=y==4;
            at_left<=x==0;
            at_right<=x==79;
            delayed_addr<=read_addr;
            endbit<=passthrough && in_last;
            data<=drain ? cq : in_data;
        end
    end

    // Delay one word for the right neighbour. Edge replication uses
    // the first or last single byte of the row, not a repeated word.
    logic pending, filt, leftmost, rightmost, last;
    logic [31:0] left, mid;
    wire [31:0] north=topzero ? cq : uq;
    wire emit = pending && (response || rightmost || !filt);
    wire [31:0] west=leftmost ? {4{mid[7:0]}} : left;
    wire [31:0] east=rightmost ? {4{mid[31:24]}} : cq;
    always_ff @(posedge clk) begin
        if(reset) pending<=0;
        else if(step) begin
            if(response || emit) pending<=response;
            if(response) begin
                left<=mid;
                mid<=cooked ? cq : data;
                filt<=cooked;
                leftmost<=at_left;
                rightmost<=at_right;
                last<=endbit;
            end
        end
    end

    logic [2:0] validpipe, lastpipe;
    always_ff @(posedge clk) begin
        if(reset) begin
            validpipe<=0; lastpipe<=0; out_valid<=0; out_last<=0;
        end else if(step) begin
            validpipe<={validpipe[1:0],emit};
            lastpipe<={lastpipe[1:0],emit && last};
            out_valid<=validpipe[2];out_last<=lastpipe[2];
        end
    end

    // round-to-nearest away from zero and then clamp to +/-2.
    // This is exact for every signed 11-bit difference.
    function automatic signed [2:0] correction(input signed [10:0] d);
        logic outside32, nonzero, two, negative, ties;
        begin
            // Collapse values outside -32..31 without a carry chain. In -32..31 only
            // the low five bits are needed. Zero low bits preserve exactly
            // the negative threshold endpoints -8 and -24.
            negative=d[10];
            outside32=d[9:5]!={5{negative}};
            ties=!(|d[2:0]);
            nonzero=outside32 || (negative ? (!d[4] || !d[3] || ties)
                                           : ( d[4] ||  d[3]));
            two=outside32 || (negative ? (!d[4] && (!d[3] || ties))
                                       : ( d[4] &&   d[3]));
            correction={negative && nonzero, (negative && nonzero) || two,
                        nonzero && !two};
        end
    endfunction
    for(genvar i=0;i<4;i=i+1) begin : lane
        logic [8:0] horizontal, vertical, vertical_hold;
        logic [7:0] a,b,c;
        logic apply_a,apply_b;
        logic signed [10:0] e;
        logic signed [2:0] delta;
        wire signed [9:0] clipped = $signed({2'b0,c}) + $signed({{7{delta[2]}},delta});
        always_ff @(posedge clk) if(step) begin
            horizontal<={1'b0,west[i*8+:8]}+{1'b0,east[i*8+:8]};
            if(response) vertical_hold<={1'b0,north[i*8+:8]}+{1'b0,south[i*8+:8]};
            vertical<=vertical_hold;
            a<=mid[i*8+:8];apply_a<=filt;
            e<=$signed({1'b0,a,2'b0})-$signed({2'b0,horizontal})-$signed({2'b0,vertical});
            b<=a;apply_b<=apply_a;
            delta<=apply_b ? correction(e) : 3'sd0;
            c<=b;
            out_data[i*8+:8]<=clipped[9] ? 8'd0 : clipped[8] ? 8'd255 : clipped[7:0];
        end
    end

`ifdef MILD_ASSERT
    logic [14:0] seen;
    always_ff @(posedge clk) begin
        if(reset) seen<=0;
        else if(accept) begin
            assert(in_last==(seen==28799));
            seen<=in_last ? 0 : seen+1'b1;
        end
        if(!reset) begin
            if(push && issue) assert(write_addr!=read_addr);
            if(issue && y!=4 && response && cooked) assert(delayed_addr!=up_addr);
            if(drain) assert(!in_ready);
        end
    end
`endif
endmodule

// Take one within-word spatial difference at each of two distances.
// Each accepted word represents exactly 16 consecutive pixels in a row.
// Only the first 4,800 words of the key are enabled. Read decision after
// two pipeline drain cycles, during the 2,400-word chroma load.
module gradient34(input wire clk,clear,accept,
             input wire [127:0] pixels,
             output logic [20:0] vertical37,coarse37, output logic compact_key);
 function automatic [7:0] distance(input [7:0] a,b);
    distance=a>b ? a-b : b-a;
 endfunction
 logic [7:0] fine,coarse;
 logic [7:0] north37[0:19];
 logic [4:0] col37;
 logic row37;
 logic [7:0] dy37;
 always_ff @(posedge clk)begin
    if(clear) begin
        col37<=0;row37<=0;vertical37<=0;coarse37<=0;
    end else begin
        if(accept)begin
            dy37<=row37 ? distance(pixels[71:64],north37[col37]) : 0;
            north37[col37]<=pixels[71:64];
            if(col37==19)begin col37<=0;row37<=1;end
            else col37<=col37+1'b1;
        end
        if(pending)begin
            vertical37<=vertical37+{13'b0,dy37};
            coarse37<=coarse37+{13'b0,coarse};
        end
    end
 end
 logic pending,add;
 logic signed [11:0] delta;
 logic signed [24:0] total;
 // 4,800 * 7 * 255 = 8,568,000, beyond signed 24-bit range.
 always_ff @(posedge clk)begin
    if(clear) begin
        pending<=0;add<=0;total<=0;
    end else begin
        pending<=accept;
        add<=pending;
        if(accept)begin
            fine<=distance(pixels[71:64],pixels[63:56]);
            coarse<=distance(pixels[71:64],pixels[7:0]);
        end
        if(pending)delta<=$signed({3'b0,coarse,1'b0})+
                          $signed({4'b0,fine})-$signed({1'b0,fine,3'b0});
        if(add)total<=total+{{13{delta[11]}},delta};
    end
 end
 assign compact_key=!total[24] && |total;
endmodule
