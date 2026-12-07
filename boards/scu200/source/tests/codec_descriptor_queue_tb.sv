`timescale 1ns/1ps
module codec_descriptor_queue_tb #(parameter int DEPTH = 2);
    typedef logic [$clog2(DEPTH)-1:0] slot_t;
    logic clk = 0;
    always #5 clk = !clk;

    logic reset = 1, reset_request = 0, adapters_idle = 0;
    wire quiesce, reset_ack;
    logic submit_valid = 0;
    wire submit_ready;
    logic [31:0] submit_tag, submit_bytes, submit_capacity;
    logic [63:0] submit_pts, submit_source, submit_destination;
    wire input_valid, input_done_ready;
    slot_t input_slot;
    logic input_ready = 0, input_done = 0;
    slot_t input_done_slot = 0;
    logic [7:0] input_status = 0;
    wire [63:0] input_source;
    wire [31:0] input_bytes;
    wire codec_valid, codec_done_ready;
    slot_t codec_slot;
    logic codec_ready = 0, codec_done = 0, codec_result_key = 0;
    slot_t codec_done_slot = 0;
    logic [7:0] codec_status = 0;
    logic [31:0] codec_result_bytes = 0;
    wire [31:0] codec_bytes, codec_tag;
    wire [63:0] codec_pts;
    wire output_valid, output_done_ready;
    slot_t output_slot;
    logic output_ready = 0, output_done = 0;
    slot_t output_done_slot = 0;
    logic [7:0] output_status = 0;
    wire [63:0] output_destination;
    wire [31:0] output_bytes;
    wire result_valid, result_key;
    slot_t result_slot;
    logic result_ready = 0;
    wire [31:0] result_tag, result_bytes;
    wire [63:0] result_pts;
    wire [7:0] result_status;
    integer cycle = 0;
    always @(posedge clk) cycle <= cycle+1;

    codec_descriptor_queue #(.MAX_PACKET_BYTES(256), .DEPTH(DEPTH)) dut (.*);

    assert property (@(posedge clk) disable iff (quiesce)
        input_valid && !input_ready |=> input_valid && $stable({input_slot,input_source,input_bytes}));
    assert property (@(posedge clk) disable iff (quiesce)
        codec_valid && !codec_ready |=> codec_valid && $stable({codec_slot,codec_bytes,codec_tag,codec_pts}));
    assert property (@(posedge clk) disable iff (quiesce)
        output_valid && !output_ready |=> output_valid && $stable({output_slot,output_destination,output_bytes}));
    assert property (@(posedge clk) disable iff (quiesce)
        result_valid && !result_ready |=>
        result_valid && $stable({result_slot,result_tag,result_pts,result_bytes,result_key,result_status}));

    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic check(input bit condition, input string description);
        if (!condition) $fatal(1, "cycle %0d: %s", cycle, description);
    endtask

    function automatic logic [63:0] pts(input logic [31:0] tag);
        return {32'h759361f1,tag} * 64'd3;
    endfunction

    function automatic logic [63:0] source(input logic [31:0] tag);
        return 64'h00000003_10000000 + 64'(tag) * 4096;
    endfunction

    function automatic logic [63:0] destination(input logic [31:0] tag);
        return 64'h00000008_20000000 + 64'(tag) * 4096;
    endfunction

    task automatic submit(input logic [31:0] tag, bytes, capacity);
        submit_valid = 1;
        submit_tag = tag;
        submit_bytes = bytes;
        submit_capacity = capacity;
        submit_pts = pts(tag);
        submit_source = source(tag);
        submit_destination = destination(tag);
        #1 check(submit_ready, "submission without a free slot");
        step();
        submit_valid = 0;
    endtask

    task automatic start_input(input slot_t slot, input logic [31:0] tag, bytes);
        input_ready = 1;
        #1 check(input_valid && input_slot == slot && input_source == source(tag) && input_bytes == bytes,
                 "ingress dispatch metadata");
        step();
        input_ready = 0;
    endtask

    task automatic end_input(input slot_t slot, input logic [7:0] status);
        input_done = 1;
        input_done_slot = slot;
        input_status = status;
        #1 check(input_done_ready, "ingress completion without ownership");
        step();
        input_done = 0;
    endtask

    task automatic start_codec(input slot_t slot, input logic [31:0] tag, bytes);
        codec_ready = 1;
        #1 check(codec_valid && codec_slot == slot && codec_tag == tag &&
                 codec_pts == pts(tag) && codec_bytes == bytes, "codec dispatch metadata");
        step();
        codec_ready = 0;
    endtask

    task automatic end_codec(input slot_t slot, input bit key, input logic [31:0] bytes);
        codec_done = 1;
        codec_done_slot = slot;
        codec_result_bytes = bytes;
        codec_result_key = key;
        #1 check(codec_done_ready, "codec result without ordered slot ownership");
        step();
        codec_done = 0;
    endtask

    task automatic start_output(input slot_t slot, input logic [31:0] tag, bytes);
        output_ready = 1;
        #1 check(output_valid && output_slot == slot &&
                 output_destination == destination(tag) && output_bytes == bytes, "egress dispatch metadata");
        step();
        output_ready = 0;
    endtask

    task automatic end_output(input slot_t slot, input logic [7:0] status);
        output_done = 1;
        output_done_slot = slot;
        output_status = status;
        #1 check(output_done_ready, "egress completion without ownership");
        step();
        output_done = 0;
    endtask

    task automatic retire(input slot_t slot, input bit key, input logic [31:0] tag, bytes, input logic [7:0] status);
        result_ready = 1;
        #1 check(result_valid && result_slot == slot && result_tag == tag &&
                 result_pts == pts(tag) && result_bytes == bytes && result_key == key &&
                 result_status == status, "retirement metadata or order");
        step();
        result_ready = 0;
    endtask

    task automatic run_three;
        submit(11, 64, 100);
        submit(22, 65, 100);
        submit(33, 66, 100);
        #1 check(!submit_ready, "three occupied slots did not block admission");
        start_input(0, 11, 64);
        end_input(0, 0);
        start_codec(0, 11, 64);
        start_input(1, 22, 65);
        end_input(1, 0);
        start_codec(1, 22, 65);
        start_input(2, 33, 66);
        end_input(2, 0);
        repeat (3) begin
            #1 check(!codec_valid && !submit_ready, "third codec picture launched before surface release");
            step();
        end
        codec_done_slot = 1;
        #1 check(!codec_done_ready, "younger result can bypass the oldest active codec picture");
        end_codec(0, 1, 80);
        start_output(0, 11, 80);
        start_codec(2, 33, 66);
        end_codec(1, 0, 79);
        end_codec(2, 0, 78);
        end_output(0, 0);
        start_output(1, 22, 79);
        end_output(1, 0);
        start_output(2, 33, 78);
        end_output(2, 0);
        retire(0, 1, 11, 80, 0);
        submit(44, 67, 100);
        start_input(0, 44, 67);
        end_input(0, 0);
        start_codec(0, 44, 67);
        retire(1, 0, 22, 79, 0);
        retire(2, 0, 33, 78, 0);
        submit(55, 68, 100);
        start_input(1, 55, 68);
        reset_request = 1;
        repeat (3) begin
            #1 check(quiesce && !reset_ack && !submit_ready && !result_valid, "reset bypassed drain");
            step();
        end
        end_input(1, 0);
        end_codec(0, 1, 81);
        adapters_idle = 1;
        step();
        #1 check(reset_ack, "drained reset did not acknowledge");
        reset_request = 0;
        step();
        submit(66, 70, 100);
        start_input(0, 66, 70);
        end_input(0, 0);
        start_codec(0, 66, 70);
        end_codec(0, 1, 82);
        start_output(0, 66, 82);
        end_output(0, 0);
        retire(0, 1, 66, 82, 0);
        #1 check(!result_valid, "stale completion after restarting");
        $display("CODEC_QUEUE_3_PASS prefetched third input, two active codec pictures, ordered fences, ring wrap, reset drain");
    endtask

    initial begin
        repeat (3) step();
        reset = 0;
        if (DEPTH == 3) begin
            run_three();
            $finish;
        end
        submit(11, 63, 100);
        submit(22, 79, 90);
        #1 check(!submit_ready && input_valid && !input_slot, "full ring or first owner");
        repeat (3) step();
        start_input(0, 11, 63);
        #1 check(!input_valid && !codec_valid, "issued before input response");
        end_input(0, 0);
        start_input(1, 22, 79);
        start_codec(0, 11, 63);
        end_input(1, 0);
        start_codec(1, 22, 79);
        #1 check(!output_valid && !result_valid, "result bypassed codec completion");
        codec_done = 1;
        codec_done_slot = 1;
        #1 check(!codec_done_ready, "younger codec result bypassed oldest");
        step();
        codec_done = 0;
        end_codec(0, 1, 74);
        start_output(0, 11, 74);
        end_codec(1, 0, 81);
        repeat (4) begin
            #1 check(!output_valid && !result_valid && !submit_ready, "egress fence released too early");
            step();
        end
        end_output(0, 0);
        start_output(1, 22, 81);
        repeat (3) begin
            #1 check(result_valid && result_tag == 11 && !submit_ready, "unretired slot was reused");
            step();
        end
        retire(0, 1, 11, 74, 0);
        submit(33, 0, 45);
        #1 check(!result_valid && !input_valid && !submit_ready, "younger rejected descriptor bypassed egress");
        end_output(1, 8'h23);
        retire(1, 0, 22, 0, 8'h23);
        retire(0, 0, 33, 0, 1);
        $display("CODEC_QUEUE_OVERLAP_PASS second codec launch before first codec result and second egress before first retire");

        submit(44, 23, 32);
        submit(55, 70, 70);
        start_input(1, 44, 23);
        end_input(1, 8'h17);
        start_input(0, 55, 70);
        end_input(0, 0);
        start_codec(0, 55, 70);
        end_codec(0, 1, 71);
        #1 check(!output_valid, "oversized result reached egress");
        retire(1, 0, 44, 0, 8'h17);
        retire(0, 0, 55, 0, 1);
        $display("CODEC_QUEUE_REJECTION_PASS submit ingress result-capacity and egress errors");

        submit(66, 97, 88);
        submit(77, 53, 95);
        start_input(1, 66, 97);
        end_input(1, 0);
        start_codec(1, 66, 97);
        start_input(0, 77, 53);
        reset_request = 1;
        repeat (3) begin
            #1 check(quiesce && !submit_ready && !reset_ack && !result_valid &&
                     !input_valid && !codec_valid && !output_valid, "unsafe command or reset acknowledgment");
            step();
        end
        end_input(0, 0);
        end_codec(1, 1, 80);
        #1 check(!reset_ack, "late stage completion bypassed adapter drain");
        adapters_idle = 1;
        step();
        #1 check(quiesce && reset_ack && !submit_ready && !result_valid, "reset did not hold the old epoch");
        step();
        reset_request = 0;
        step();
        #1 check(!quiesce && !reset_ack && submit_ready && !codec_done_ready && !input_done_ready,
                 "reset leaked ownership or failed to admit a new descriptor");
        submit(88, 40, 55);
        start_input(0, 88, 40);
        end_input(0, 0);
        start_codec(0, 88, 40);
        end_codec(0, 0, 24);
        start_output(0, 88, 24);
        end_output(0, 0);
        retire(0, 0, 88, 24, 0);
        #1 check(submit_ready && !result_valid, "stale or duplicate final completion");
        $display("CODEC_QUEUE_RESET_PASS old input and codec completions drained, first post-reset result fenced");
        $display("CODEC_QUEUE_PASS cycles=%0d", cycle);
        $finish;
    end

    initial begin
        #10000 $fatal(1, "queue simulation watchdog");
    end
endmodule
