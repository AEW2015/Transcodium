// Private experiment: two coding-unit-pair line banks overlap prefetch and emit.
module p4v2_nv12_coding_unit_reader_window_avc4 #(
 parameter int LUMA_PITCH=1920, CHROMA_PITCH=1920, READ_WINDOW=8
)(
 input logic clk,reset,cmd_valid,output logic cmd_ready,input logic [63:0] luma_base,chroma_base,
 output logic arvalid,input logic arready,output logic [63:0] araddr,
 input logic rvalid,output logic rready,input logic rlast,input logic [1:0] rresp,input logic [255:0] rdata,
 output logic sample_valid,input logic sample_ready,output logic [31:0] sample_data,output logic sample_last,
 output logic done_valid,input logic done_ready,output logic [1:0] done_status
);
 localparam logic [63:0] LUMA_EXTENT=1079*64'(LUMA_PITCH)+64'd1920,CHROMA_EXTENT=539*64'(CHROMA_PITCH)+64'd1920;
 typedef enum logic [1:0] {IDLE,ACTIVE,REPORT} state_t;
 state_t state;
 logic [64:0] luma_end,chroma_end;
 logic valid_window;
 logic [255:0] lines[2][24];
 logic [1:0] bank_valid;
 logic pref_bank,emit_bank,pref_active,failed,address_held,hold_on_fail;
 logic [63:0] y_band_address,uv_band_address,uv_column_address;
 logic [10:0] column_offset;
 logic [5:0] pair_column;
 logic [6:0] band,pref_band;
 logic [12:0] pairs_started,pairs_emitted;
 logic [4:0] offered,retired,offered_next,retired_next;
 logic [8:0] sample_index;
 logic second_unit,issue,receive,retire,bad_reply,fault_drained;
 typedef struct packed {logic [4:0] line;logic [3:0][4:0] byte_offset;} sample_selection_t;
 sample_selection_t selection;
 function automatic sample_selection_t select_sample(input logic [8:0] index,input logic pair_half);
  sample_selection_t decoded;
  decoded.line=index[8]?{2'b10,index[5:3]}:{1'b0,index[7:4]};
  for(int lane=0;lane<4;lane++)decoded.byte_offset[lane]=index[8]?{pair_half,index[2],2'(lane),index[6]}:{pair_half,index[3:2],2'(lane)};
  return decoded;
 endfunction
 initial begin
  if(LUMA_PITCH<1920||CHROMA_PITCH<1920||LUMA_PITCH%32||CHROMA_PITCH%32||READ_WINDOW<1||READ_WINDOW>24)$error("invalid reader parameters");
 end
 assign luma_end={1'b0,luma_base}+{1'b0,LUMA_EXTENT};
 assign chroma_end={1'b0,chroma_base}+{1'b0,CHROMA_EXTENT};
 assign valid_window=luma_base[4:0]==0&&chroma_base[4:0]==0&&!luma_end[64]&&!chroma_end[64]&&(luma_end<={1'b0,chroma_base}||chroma_end<={1'b0,luma_base});
 assign cmd_ready=!reset&&state==IDLE;
 assign arvalid=!reset&&state==ACTIVE&&pref_active&&offered<24&&(address_held||(!failed&&offered-retired<5'(READ_WINDOW)));
 assign rready=!reset&&state==ACTIVE&&pref_active&&retired<offered;
 assign issue=arvalid&&arready;assign receive=rvalid&&rready;assign retire=receive&&rlast;assign bad_reply=receive&&(!rlast||rresp!=0);
 assign offered_next=offered+5'(issue);assign retired_next=retired+5'(retire);
 assign sample_valid=!reset&&state==ACTIVE&&bank_valid[emit_bank]&&(!failed||hold_on_fail);
 assign sample_last=sample_valid&&pairs_emitted==13'd4079&&second_unit&&sample_index==380;
 assign done_valid=!reset&&state==REPORT;
 for(genvar lane=0;lane<4;lane++)begin:pixels
  assign sample_data[8*lane+:8]=lines[emit_bank][selection.line][{selection.byte_offset[lane],3'd0}+:8];
 end
 always_ff @(posedge clk)begin
  if(reset)begin state<=IDLE;bank_valid<=0;pref_active<=0;failed<=0;address_held<=0;hold_on_fail<=0;done_status<=0;end
  else begin
   address_held<=arvalid&&!arready;
   case(state)
    IDLE:if(cmd_valid)begin
     done_status<=valid_window?0:1;bank_valid<=0;pref_bank<=0;emit_bank<=0;pref_active<=0;failed<=0;hold_on_fail<=0;
     y_band_address<=luma_base;uv_band_address<=chroma_base;column_offset<=0;pair_column<=0;band<=0;pairs_started<=0;pairs_emitted<=0;
     sample_index<=0;second_unit<=0;selection<=select_sample(0,0);
     state<=valid_window?ACTIVE:REPORT;
    end
    ACTIVE:begin
     if(!pref_active&&!failed&&pairs_started<4080&&!bank_valid[pref_bank])begin
      pref_active<=1;offered<=0;retired<=0;pref_band<=band;
      araddr<=y_band_address+64'(column_offset);uv_column_address<=uv_band_address+64'(column_offset);
      pairs_started<=pairs_started+1'b1;
      if(pair_column==59)begin pair_column<=0;column_offset<=0;band<=band+1'b1;y_band_address<=y_band_address+64'd16*64'(LUMA_PITCH);uv_band_address<=uv_band_address+64'd8*64'(CHROMA_PITCH);end
      else begin pair_column<=pair_column+1'b1;column_offset<=column_offset+11'd32;end
     end
     if(pref_active)begin
      offered<=offered_next;retired<=retired_next;
      if(issue)begin
       if(offered==15)araddr<=uv_column_address;
       else if(offered<15&&(pref_band!=67||offered<7))araddr<=araddr+64'(LUMA_PITCH);
       else if(offered>15&&offered<23&&(pref_band!=67||offered<19))araddr<=araddr+64'(CHROMA_PITCH);
      end
      if(retire&&!failed&&!bad_reply)lines[pref_bank][retired]<=rdata;
      if(bad_reply)begin failed<=1;done_status<=2;hold_on_fail<=sample_valid&&!sample_ready;end
      if(!failed&&!bad_reply&&retired_next==24)begin bank_valid[pref_bank]<=1;pref_bank<=!pref_bank;pref_active<=0;end
     end
     if(sample_valid&&sample_ready)begin
      if(failed)hold_on_fail<=0;
      else if(sample_index!=380)begin sample_index<=sample_index+9'd4;selection<=select_sample(sample_index+9'd4,second_unit);end
      else if(sample_last)begin bank_valid[emit_bank]<=0;state<=REPORT;end
      else begin sample_index<=0;second_unit<=!second_unit;selection<=select_sample(0,!second_unit);
       if(second_unit)begin bank_valid[emit_bank]<=0;emit_bank<=!emit_bank;pairs_emitted<=pairs_emitted+1'b1;end
      end
     end
     if(failed&&offered_next==retired_next&&!(arvalid&&!arready)&&!hold_on_fail)state<=REPORT;
    end
    REPORT:if(done_ready)state<=IDLE;
    default:state<=IDLE;
   endcase
  end
 end
endmodule
