// Isolated arbitration experiment: two lanes, one ordered response channel.
// Reset is legal only with a drained or simultaneously reset downstream fabric.
// Tokens are compact lane-local identities; picture/epoch ownership stays in the caller.
module p4v2_slice_read_arbiter #(
    parameter int DEPTH=8, TAG_WIDTH=16, DATA_WIDTH=256
) (
    input logic clk, reset,
    input logic [1:0] req_valid,
    output logic [1:0] req_ready,
    input logic [1:0][63:0] req_addr,
    input logic [1:0][TAG_WIDTH-1:0] req_tag,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [63:0] mem_req_addr,
    input logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input logic [DATA_WIDTH-1:0] mem_rsp_data,
    input logic mem_rsp_last,
    output logic [1:0] rsp_valid,
    input logic [1:0] rsp_ready,
    output logic [1:0][TAG_WIDTH-1:0] rsp_tag,
    output logic [1:0][DATA_WIDTH-1:0] rsp_data
);
    localparam int PW=$clog2(DEPTH);
    logic [PW-1:0] rd,wr;
    logic [PW:0] count;
    logic [DEPTH-1:0] qlane;
    logic [DEPTH-1:0][TAG_WIDTH-1:0] qtag;
    logic rr, locked, locked_lane, selected, selected_valid, head_lane, push, pop, deliver;
    initial if (DEPTH<2 || (DEPTH & (DEPTH-1)) != 0) $error("DEPTH must be a power of two >=2");
    always_comb begin
        selected=rr; selected_valid=0;
        if (locked) begin selected=locked_lane; selected_valid=req_valid[locked_lane]; end
        else if (req_valid[rr]) begin selected=rr; selected_valid=1; end
        else if (req_valid[!rr]) begin selected=!rr; selected_valid=1; end
        req_ready=0;
        mem_req_valid=!reset && selected_valid && count < (PW+1)'(DEPTH);
        mem_req_addr=req_addr[selected];
        if (mem_req_valid && mem_req_ready) req_ready[selected]=1;
        head_lane=qlane[rd];
        mem_rsp_ready=!reset && count != 0 && (!rsp_valid[head_lane] || rsp_ready[head_lane]);
        push=mem_req_valid && mem_req_ready;
        deliver=mem_rsp_valid && mem_rsp_ready;
        pop=deliver && mem_rsp_last;
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            rd<=0;wr<=0;count<=0;rr<=0;locked<=0;locked_lane<=0;
            rsp_valid<=0;rsp_tag<=0;rsp_data<=0;
        end else begin
            for (int lane=0;lane<2;lane++)
                if (rsp_valid[lane] && rsp_ready[lane]) rsp_valid[lane]<=0;
            if (deliver) begin
                rsp_valid[head_lane]<=1;
                rsp_tag[head_lane]<=qtag[rd];
                rsp_data[head_lane]<=mem_rsp_data;
            end
            if (pop) rd<=rd+1'b1;
            if (push) begin
                qlane[wr]<=selected;qtag[wr]<=req_tag[selected];wr<=wr+1'b1;
                rr<=!selected;locked<=0;
            end else if (mem_req_valid && !mem_req_ready) begin
                locked<=1;locked_lane<=selected;
            end
            case ({push,pop})
                2'b10: count<=count+1'b1;
                2'b01: count<=count-1'b1;
                default: ;
            endcase
        end
    end
endmodule
