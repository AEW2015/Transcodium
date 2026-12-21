// Streaming slice header for the checked 32x32 x265 parameter-set envelope:
// PPS 0, POC LSB width 8, one list-0 reference, no weights, TMVP, SAO or
// deblocking, and slice_qp_y = 26 + slice_qp_delta. Stop exactly on the CABAC
// byte boundary. Kick start on the accepted VCL header event.
module hevc_slice_header_reader(
    input logic clk, rst, start, cancel,
    input logic [5:0] nal_type,
    input logic s_valid,
    input logic [7:0] s_data,
    output logic s_ready, done,
    output logic [3:0] error,
    output logic inter, multi_merge, merge_suffix,
    output logic [5:0] qp,
    output logic [7:0] poc
);
    typedef enum logic [4:0] {IDLE, FIRST, PRIOR, PPS, TYPE_PREFIX, TYPE_SECOND, TYPE_VALUE,
        POC, RPS_SPS, NEG_COUNT, POS_ZERO, DELTA, USED, ACTIVE_OVERRIDE, ACTIVE_ZERO,
        MERGE_COUNT, QP_DELTA, ONE, ALIGN_ZERO, COMPLETE} state_t;
    state_t state;
    logic idr;
    logic [7:0] byte_data;
    logic [3:0] remain, ue_zeros, ue_left, refs_left;
    logic [11:0] ue_word;
    logic [3:0] poc_left;
    logic first_ref;
    logic parsing_suffix;
    logic bit_value, read_ue, ue_finishes;
    logic [11:0] ue_result;
    assign s_ready=state!=IDLE && state!=COMPLETE && remain==0;
    assign bit_value=byte_data[7];
    assign read_ue=state inside {NEG_COUNT,DELTA,MERGE_COUNT,QP_DELTA};
    assign ue_finishes=parsing_suffix ? ue_left==1 : bit_value && ue_zeros==0;
    assign ue_result=parsing_suffix ? {ue_word[10:0],bit_value}-12'd1 : 0;
    assign done=state==COMPLETE;

    always_ff @(posedge clk) begin
        if(rst || cancel) begin state<=IDLE; remain<=0; error<=0; end
        else if(start) begin
            state<=FIRST;
            idr<=nal_type==19 || nal_type==20;
            inter<=0; multi_merge<=0; merge_suffix<=0; qp<=0; poc<=0;
            remain<=0; ue_zeros<=0; parsing_suffix<=0; error<=0;
        end else if(state==COMPLETE) state<=IDLE;
        else if(s_ready && s_valid) begin byte_data<=s_data; remain<=8; end
        else if(remain!=0 && state!=IDLE) begin
            byte_data<=byte_data<<1;
            remain<=remain-1'b1;
            if(read_ue) begin
                if(ue_finishes) begin
                    ue_zeros<=0;
                    parsing_suffix<=0;
                    case(state)
                        NEG_COUNT: begin
                            if(ue_result==0 || ue_result>15) begin state<=COMPLETE;error<=4;end
                            else begin refs_left<=ue_result[3:0];first_ref<=1;state<=POS_ZERO;end
                        end
                        DELTA: begin
                            if(first_ref && ue_result!=0) begin state<=COMPLETE;error<=4;end
                            else state<=USED;
                        end
                        MERGE_COUNT: begin
                            if(ue_result>4) begin state<=COMPLETE;error<=5;end
                            else begin multi_merge<=ue_result<4;merge_suffix<=ue_result<3;state<=QP_DELTA;end
                        end
                        default: begin : signed_qp
                            int delta;
                            delta=ue_result[0] ? (int'(ue_result)+1)/2 : -(int'(ue_result)/2);
                            if(delta < -26 || delta > 25) begin state<=COMPLETE;error<=6;end
                            else begin qp<=6'(26+delta);state<=ONE;end
                        end
                    endcase
                end else if(!parsing_suffix) begin
                    if(bit_value) begin parsing_suffix<=1;ue_left<=ue_zeros;ue_word<=1;end
                    else if(ue_zeros==10) begin state<=COMPLETE;error<=7;end
                    else ue_zeros<=ue_zeros+1'b1;
                end else begin ue_left<=ue_left-1'b1;ue_word<={ue_word[10:0],bit_value};end
            end else begin
                case(state)
                    FIRST: if(!bit_value) begin state<=COMPLETE;error<=1;end else state<=idr ? PRIOR : PPS;
                    PRIOR: state<=PPS;
                    PPS: if(!bit_value) begin state<=COMPLETE;error<=2;end else state<=TYPE_PREFIX;
                    TYPE_PREFIX: if(bit_value) begin state<=COMPLETE;error<=3;end else state<=TYPE_SECOND;
                    TYPE_SECOND: if(!bit_value) begin state<=COMPLETE;error<=3;end else state<=TYPE_VALUE;
                    TYPE_VALUE: begin
                        if(bit_value!=idr) begin state<=COMPLETE;error<=3;end
                        else begin inter<=!idr;poc_left<=8;state<=idr ? QP_DELTA : POC;end
                    end
                    POC: begin
                        poc<={poc[6:0],bit_value};poc_left<=poc_left-1'b1;
                        if(poc_left==1) state<=RPS_SPS;
                    end
                    RPS_SPS: if(bit_value) begin state<=COMPLETE;error<=4;end else state<=NEG_COUNT;
                    POS_ZERO: if(!bit_value) begin state<=COMPLETE;error<=4;end else state<=DELTA;
                    USED: begin
                        if(first_ref && !bit_value) begin state<=COMPLETE;error<=4;end
                        else begin
                            refs_left<=refs_left-1'b1;first_ref<=0;
                            state<=refs_left==1 ? ACTIVE_OVERRIDE : DELTA;
                        end
                    end
                    ACTIVE_OVERRIDE: state<=bit_value ? ACTIVE_ZERO : MERGE_COUNT;
                    ACTIVE_ZERO: if(!bit_value) begin state<=COMPLETE;error<=4;end else state<=MERGE_COUNT;
                    ONE: if(!bit_value) begin state<=COMPLETE;error<=8;end
                         else state<=remain==1 ? COMPLETE : ALIGN_ZERO;
                    ALIGN_ZERO: if(bit_value) begin state<=COMPLETE;error<=8;end
                                else if(remain==1) state<=COMPLETE;
                    default: begin state<=COMPLETE;error<=8;end
                endcase
            end
        end
    end
endmodule
