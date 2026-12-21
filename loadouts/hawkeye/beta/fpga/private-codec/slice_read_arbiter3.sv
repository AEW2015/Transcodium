// Isolated arbitration experiment: three lanes, one ordered response channel.
// Reset is legal only with a drained or simultaneously reset downstream fabric.
// Tokens are compact lane-local identities; picture/epoch ownership stays in the caller.
module slice_read_arbiter3 #(
    parameter int DEPTH=8, TAG_WIDTH=16, DATA_WIDTH=256
) (
    input logic clk, reset,
    input logic [2:0] req_valid,
    output logic [2:0] req_ready,
    input logic [2:0][63:0] req_addr,
    input logic [2:0][TAG_WIDTH-1:0] req_tag,
    output logic mem_req_valid,
    input logic mem_req_ready,
    output logic [63:0] mem_req_addr,
    input logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input logic [DATA_WIDTH-1:0] mem_rsp_data,
    input logic mem_rsp_last,
    input logic mem_rsp_error,
    output logic [2:0] rsp_valid,
    output logic [2:0] rsp_error,
    input logic [2:0] rsp_ready,
    output logic [2:0][TAG_WIDTH-1:0] rsp_tag,
    output logic [2:0][DATA_WIDTH-1:0] rsp_data
);
    localparam int PW=$clog2(DEPTH);
    logic [PW-1:0] rd,wr;
    logic [PW:0] count;
    (* ramstyle = "logic" *) logic [DEPTH-1:0][1:0] qlane;
    logic [DEPTH-1:0][TAG_WIDTH-1:0] qtag;
    logic [1:0] rr, selected;
    (* preserve *) logic [1:0] head_lane;
    (* preserve *) logic [TAG_WIDTH-1:0] head_tag;
    wire [PW-1:0] next_rd = rd+1'b1;
    logic selected_valid, push, pop, deliver;
    // Register the arbitrated address before the nested DDR command muxes.
    // Accepting a lane request reserves its response ledger entry immediately.
    // These two registers are fixed banks. A free bank samples privately;
    // only a lane handshake publishes the address and advances write parity.
    (* preserve, dont_retime *) logic [63:0] request_head, request_tail;
    (* preserve, dont_retime *) logic request_read_bank, request_write_bank;
    logic issue;
    logic [1:0] request_count;
    wire request_space = request_count != 2;
    assign mem_req_valid = !reset && request_count != 0;
    assign mem_req_addr = request_read_bank ? request_tail : request_head;
    assign issue = mem_req_valid && mem_req_ready;

    always_ff @(posedge clk) begin
        if (request_space && !request_write_bank)
            request_head <= req_addr[selected];
        if (request_space && request_write_bank)
            request_tail <= req_addr[selected];
    end
    // Isolate Bank A's read-credit enable from qlane and lane backpressure.
    // The head beat is stable while the selected lane's output register is full.
    logic [DATA_WIDTH-1:0] response_data[2];
    logic [1:0] response_last, response_error;
    logic response_rd, response_wr, response_push, response_last_accepted;
    logic [1:0] response_count;
    logic [PW:0] responses_pending;
    wire response_space = response_count != 2;
    assign mem_rsp_ready = !reset && (responses_pending != 0) && response_space;
    assign response_push = mem_rsp_valid && mem_rsp_ready;

    // A free response bank may capture before ownership is published. The
    // count and write pointer move only for an accepted response.
    for (genvar bank = 0; bank < 2; bank++) begin : input_payload
        always_ff @(posedge clk)
            if (response_space && response_wr == 1'(bank))
                response_data[bank] <= mem_rsp_data;
    end

    // Only the delivered lane publishes valid. Wide payload capture depends
    // on the receiving lane's slot alone, so response count and tag selection
    // stay off the data enables. A held valid lane keeps its beat unchanged.
    for (genvar lane = 0; lane < 3; lane++) begin : lane_payload
        always_ff @(posedge clk)
            if (!rsp_valid[lane] || rsp_ready[lane])
                rsp_data[lane] <= response_data[response_rd];
    end
    assign response_last_accepted = response_push && mem_rsp_last;
    initial if (DEPTH<2 || (DEPTH & (DEPTH-1)) != 0) $error("DEPTH must be a power of two >=2");
    always_comb begin
        selected=rr; selected_valid=0;
        case (rr)
                0: begin if(req_valid[0])begin selected=0;selected_valid=1;end else if(req_valid[1])begin selected=1;selected_valid=1;end else if(req_valid[2])begin selected=2;selected_valid=1;end end
                1: begin if(req_valid[1])begin selected=1;selected_valid=1;end else if(req_valid[2])begin selected=2;selected_valid=1;end else if(req_valid[0])begin selected=0;selected_valid=1;end end
                default: begin if(req_valid[2])begin selected=2;selected_valid=1;end else if(req_valid[0])begin selected=0;selected_valid=1;end else if(req_valid[1])begin selected=1;selected_valid=1;end end
        endcase
        req_ready=0;
        push=!reset && selected_valid && count < (PW+1)'(DEPTH) && request_space;
        if (push) req_ready[selected]=1;
        deliver=!reset && count != 0 && response_count != 0 &&
            (!rsp_valid[head_lane] || rsp_ready[head_lane]);
        pop=deliver && response_last[response_rd];
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            rd<=0;wr<=0;count<=0;rr<=0;
            request_count<=0;
            request_read_bank<=0;
            request_write_bank<=0;
            rsp_valid<=0;rsp_error<=0;rsp_tag<=0;
            response_rd<=0;response_wr<=0;response_count<=0;responses_pending<=0;
            head_lane<=0;head_tag<=0;
        end else begin
            // Capacity and push/issue rules are unchanged. When full, push
            // is inhibited even if issue is simultaneous, exactly as before.
            if (issue) request_read_bank <= ~request_read_bank;
            if (push) request_write_bank <= ~request_write_bank;
            case ({push, issue})
                2'b10: request_count <= request_count + 1'b1;
                2'b01: request_count <= request_count - 1'b1;
                default: ;
            endcase
            if (response_push) begin
                response_last[response_wr] <= mem_rsp_last;
                response_error[response_wr] <= mem_rsp_error;
                response_wr <= ~response_wr;
            end
            if (deliver) response_rd <= ~response_rd;
            case ({response_push, deliver})
                2'b10: response_count <= response_count + 1'b1;
                2'b01: response_count <= response_count - 1'b1;
                default: ;
            endcase
            case ({issue, response_last_accepted})
                2'b10: responses_pending <= responses_pending + 1'b1;
                2'b01: responses_pending <= responses_pending - 1'b1;
                default: ;
            endcase
            for (int lane=0;lane<3;lane++)
                if (rsp_valid[lane] && rsp_ready[lane]) rsp_valid[lane]<=0;
            if (deliver) begin
                rsp_valid[head_lane]<=1;
                rsp_error[head_lane]<=response_error[response_rd];
                rsp_tag[head_lane]<=head_tag;
            end
            // Prime an empty queue from the accepted request. On the last
            // delivery, a simultaneous new request replaces the cached head.
            if (push && (count==0 || (pop && count==1))) begin
                head_lane<=selected;
                head_tag<=req_tag[selected];
            end else if (pop && count>1) begin
                head_lane<=qlane[next_rd];
                head_tag<=qtag[next_rd];
            end
            if (pop) rd<=next_rd;
            if (push) begin
                qlane[wr]<=selected;qtag[wr]<=req_tag[selected];wr<=wr+1'b1;
                rr<=selected==2 ? 0 : selected+1'b1;
            end
            case ({push,pop})
                2'b10: count<=count+1'b1;
                2'b01: count<=count-1'b1;
                default: ;
            endcase
        end
    end
endmodule
