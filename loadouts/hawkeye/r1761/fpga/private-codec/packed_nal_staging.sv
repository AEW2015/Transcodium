module p300_nal_fifo #(
    parameter int WIDTH = 80,
    DEPTH = 256,
    ADDR_BITS = $clog2(DEPTH),
    parameter bit CAPTURE_BYPASS_EARLY = 1'b0
) (
    input logic clk, rst, flush,
    input logic in_valid,
    output logic in_ready,
    input logic [WIDTH-1:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [WIDTH-1:0] out_data,
    output logic [ADDR_BITS:0] used
);
    (* ramstyle = "M20K" *) logic [WIDTH-1:0] mem [DEPTH];
    logic [ADDR_BITS-1:0] rd, wr;
    logic [ADDR_BITS:0] ram_count;
    logic head_valid, head_is_ram;
    logic [WIDTH-1:0] ram_read_q, bypass_data;
    logic push, pop, read_ram, direct, write_ram;

    initial begin
        if (DEPTH < 2)
            $error("DEPTH must be at least 2");
    end

    assign used = ram_count + (ADDR_BITS+1)'(head_valid);
    assign out_valid = !rst && !flush && head_valid;
    assign out_data = head_is_ram ? ram_read_q : bypass_data;
    assign pop = out_valid && out_ready;
    assign in_ready = !rst && !flush && used < (ADDR_BITS+1)'(DEPTH);
    assign push = in_valid && in_ready;
    assign read_ram = !rst && !flush && (!head_valid || pop) && ram_count != 0;
    assign direct = push && (!head_valid || pop) && ram_count == 0;
    assign write_ram = push && !direct;

    if (CAPTURE_BYPASS_EARLY) begin : early_bypass
        (* preserve, dont_retime *) logic [WIDTH-1:0] bypass_lo, bypass_hi;
        logic selected_bank;

        assign bypass_data = selected_bank ? bypass_hi : bypass_lo;

        // The other bank can sample freely. Direct capture publishes it
        // on the same edge as the original bypass write.
        always_ff @(posedge clk) begin
            if (selected_bank) bypass_lo <= in_data;
            else bypass_hi <= in_data;
            if (rst || flush) selected_bank <= 0;
            else if (direct) selected_bank <= !selected_bank;
        end
    end else begin : direct_bypass
        always_ff @(posedge clk)
            if (!rst && !flush && direct) bypass_data <= in_data;
    end

    always_ff @(posedge clk) begin
        if (rst || flush) begin
            rd <= 0;
            wr <= 0;
            ram_count <= 0;
            head_valid <= 0;
            head_is_ram <= 0;
        end else begin
            if (read_ram) begin
                rd <= rd == ADDR_BITS'(DEPTH-1) ? '0 : rd + 1'b1;
                head_valid <= 1;
                head_is_ram <= 1;
            end else if (direct) begin
                head_valid <= 1;
                head_is_ram <= 0;
            end else if (pop)
                head_valid <= 0;

            if (write_ram)
                wr <= wr == ADDR_BITS'(DEPTH-1) ? '0 : wr + 1'b1;

            case ({write_ram, read_ram})
                2'b10: ram_count <= ram_count + 1'b1;
                2'b01: ram_count <= ram_count - 1'b1;
                default: ;
            endcase
        end
    end

    // Synchronous read and independent write ports, with no reset on RAM data.
    always_ff @(posedge clk) begin
        if (write_ram)
            mem[wr] <= in_data;
        if (read_ram)
            ram_read_q <= mem[rd];
    end
endmodule

// Private three-lane, byte-input to packed access-unit word staging.
// Store only payload. One end marker per lane is implicit at occupancy one after the final push.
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
    logic [2:0][31:0] fifo_data;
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
        p300_nal_fifo #(
            .WIDTH(32), .DEPTH(WORD_DEPTH), .CAPTURE_BYPASS_EARLY(lane == 2)
        ) fifo (
            .clk,.rst,.flush(clear),.in_valid(fifo_push[lane]),.in_ready(fifo_in_ready[lane]),
            .in_data(assembled[lane]),
            .out_valid(fifo_valid[lane]),.out_ready(fifo_ready[lane]),.out_data(fifo_data[lane]),.used(local_used));
        // After the last byte, lane_last prevents all further writes.
        // used includes the head even on direct capture and concurrent pop.
        logic [2:0] tail_count;
        always_ff @(posedge clk) begin
            if(clear) tail_count<=0;
            else if(fifo_push[lane]&&in_last[lane])
                tail_count<={1'b0,partial_count[lane]}+3'd1;
        end
        assign join_last[lane]=lane_last[lane]&&(local_used==1);
        assign join_count[lane]=join_last[lane]?tail_count:3'd4;
        assign join_data[lane]=fifo_data[lane];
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
