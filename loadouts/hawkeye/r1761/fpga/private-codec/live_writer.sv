// Experimental direct line owner for private full-model integration.
module p4v2_live_writer #(parameter int ADDR_BITS=33)(
 input logic clk,rst,start_valid,output logic start_ready,input logic [ADDR_BITS-1:0] surface_base,
 input logic line_valid,output logic line_ready,input logic [16:0] line_addr,input logic [255:0] line_data,
 input logic line_done,line_fault,output logic line_abort,
 input logic decode_done_valid,output logic decode_done_ready,input logic [4:0] decode_status,
 output logic done_valid,surface_valid,input logic done_ready,output logic [7:0] done_status,output logic [ADDR_BITS-1:0] published_base,
 output logic awvalid,input logic awready,output logic [ADDR_BITS-1:0] awaddr,output logic wvalid,input logic wready,output logic [255:0] wdata,output logic [31:0] wstrb,
 input logic bvalid,output logic bready,input logic [1:0] bresp,input logic [6:0] bid
);
 typedef enum logic [1:0] {IDLE,FILL,DRAIN,REPORT} state_t;
 state_t state; logic [ADDR_BITS-1:0] base; logic [7:0] fault; logic sending,aw_sent,w_sent,window_finished;
 logic [4:0] pending_b; logic pair_sent,response,bad_response,decode_finished,issue; logic [16:0] written_lines;
 assign start_ready=!rst&&state==IDLE;
 assign decode_done_ready=!rst&&state==FILL;
 assign decode_finished=decode_done_valid&&decode_done_ready;
 assign awvalid=!rst&&sending&&!aw_sent;
 assign wvalid=!rst&&sending&&!w_sent;
 assign wstrb='1;
 assign bready=!rst&&pending_b!=0;
 assign response=bvalid&&bready;
 assign bad_response=response&&(bresp!=0||bid!=0);
 assign line_abort=fault!=0||bad_response||line_fault||(decode_finished&&decode_status!=0);
 assign line_ready=!rst&&(state==FILL||state==DRAIN) && (line_abort || (!sending&&pending_b<16));
 assign issue=line_valid&&line_ready&&!line_abort;
 assign pair_sent=sending&&(aw_sent||awready)&&(w_sent||wready);
 assign done_valid=!rst&&state==REPORT;
 assign surface_valid=done_valid&&done_status==0;
 assign published_base=base;
 always_ff @(posedge clk) begin
  if(rst) begin state<=IDLE;fault<=0;sending<=0;pending_b<=0;window_finished<=0;written_lines<=0;end
  else begin
   case(state)
    IDLE: if(start_valid&&start_ready) begin base<=surface_base;fault<=surface_base[4:0]!=0 ? 8'hf1 : 0;pending_b<=0;sending<=0;window_finished<=0;written_lines<=0;state<=FILL;end
    FILL: if(decode_finished) state<=DRAIN;
    DRAIN: if(window_finished&&!sending&&pending_b==0) begin done_status<=fault!=0 ? fault : written_lines!=17'd97200 ? 8'hf3 : 0;state<=REPORT;end
    REPORT: if(done_ready)state<=IDLE;
    default:state<=IDLE;
   endcase
   if(state==FILL||state==DRAIN) begin
    if(line_done)window_finished<=1;
    if(fault==0)begin
     if(bad_response)fault<=8'hf2;
     else if(line_fault)fault<=8'hf1;
     else if(decode_finished&&decode_status!=0)fault<={3'b0,decode_status};
    end
    if(issue)begin awaddr<=base+ADDR_BITS'({line_addr,5'b0});wdata<=line_data;sending<=1;aw_sent<=0;w_sent<=0;end
    else if(sending)begin if(awvalid&&awready)aw_sent<=1;if(wvalid&&wready)w_sent<=1;if(pair_sent)sending<=0;end
    if(response)written_lines<=written_lines+1'b1;
    case({pair_sent,response}) 2'b10:pending_b<=pending_b+1'b1;2'b01:pending_b<=pending_b-1'b1;default:;endcase
   end
  end
 end
endmodule
