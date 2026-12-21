`timescale 1ns/1ps

module frame_gate_two_slots_tb;
    import hawkeye_frame_pkg::*;

    logic clk = 0, reset_n = 0;
    always #5 clk = !clk;

    logic admission_open = 1, persona_random_access_required = 1;
    logic [31:0] persona_epoch = 7, stream_epoch;
    logic stream_reset_valid = 0, stream_reset_ready, stream_reset_done, stream_backend_idle = 1;
    logic random_access_completed, stream_idle;
    logic [1:0] slot_free;
    frame_command_t command, persona_command;
    logic command_valid = 0, command_ready;
    logic persona_command_valid, persona_command_ready = 0, force_keyframe;
    persona_result_t persona_result;
    logic persona_result_valid = 0;
    frame_tag_t fence_tag, host_release_tag, persona_release_tag;
    logic fence_valid = 0, host_release_valid = 0, persona_release_valid;
    frame_completion_t completion;
    logic completion_valid, completion_ready = 0;
    logic range_checks_passed;

    frame_gate_two_slots dut (.*);
    frame_gate_two_slots_limits limits (.clk, .passed(range_checks_passed));

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    function automatic frame_tag_t tag(input logic [31:0] sequence_id);
        return {persona_epoch, stream_epoch, sequence_id};
    endfunction

    task automatic form(input logic [31:0] sequence_id, input logic random_access);
        command = '0;
        command.tag = tag(sequence_id);
        command.input_buffer = sequence_id + 100;
        command.output_buffer = sequence_id + 200;
        command.input_address = sequence_id[0] ? 64'h400000 : 0;
        command.output_address = sequence_id[0] ? 64'hf40000 : 64'hb40000;
        command.input_length = 1024;
        command.output_capacity = 65536;
        command.pts = 64'(sequence_id) * 1000;
        command.dts = 64'(sequence_id) * 1000;
        command.random_access = random_access;
        #1;
    endtask

    task automatic submit;
        command_valid = 1;
        #1;
        if (!command_ready) $fatal(1, "descriptor was not accepted");
        tick();
        command_valid = 0;
    endtask

    task automatic report_result(input logic [31:0] sequence_id, input logic keyframe, input logic [31:0] length);
        persona_result = {tag(sequence_id), length, FRAME_OK, keyframe};
        persona_result_valid = 1;
        tick();
        persona_result_valid = 0;
    endtask

    task automatic publish_fence(input frame_tag_t value);
        fence_tag = value;
        fence_valid = 1;
        tick();
        fence_valid = 0;
    endtask

    task automatic retire(input logic [31:0] sequence_id, input logic [7:0] status, input logic [31:0] length);
        if (!completion_valid || completion.tag != tag(sequence_id) || completion.status != status ||
            completion.output_length != length || completion.output_buffer != sequence_id + 200 ||
            completion.dts != 64'(sequence_id) * 1000 || completion.pts != 64'(sequence_id) * 1000)
            $fatal(1, "unexpected fenced completion for sequence %0d", sequence_id);
        completion_ready = 1;
        tick();
        completion_ready = 0;
    endtask

    task automatic release_tag(input frame_tag_t value, input logic expected);
        host_release_tag = value;
        host_release_valid = 1;
        #1;
        if (persona_release_valid != expected || (expected && persona_release_tag != value))
            $fatal(1, "incorrect release qualification");
        tick();
        host_release_valid = 0;
    endtask

    initial begin
        command = '0;
        persona_result = '0;
        fence_tag = '0;
        host_release_tag = '0;
        tick();
        reset_n = 1;
        tick();

        form(0, 0);
        submit();
        retire(0, NEED_RANDOM_ACCESS, 0);
        if (!stream_idle) $fatal(1, "local rejection retained an output lease");

        form(2, 1);
        submit();
        form(3, 0);
        if (command_ready || !persona_command_valid || !force_keyframe)
            $fatal(1, "dependent frame admitted before access-point fence");
        // The persona can return its tagged fence on the command edge.
        persona_command_ready = 1;
        fence_tag = tag(2);
        fence_valid = 1;
        persona_result = {32'd6, stream_epoch, 32'd2, 32'd777, FRAME_OK, 1'b1};
        persona_result_valid = 1;
        tick();
        fence_valid = 0;
        persona_result_valid = 0;
        persona_command_ready = 0;
        if (completion_valid) $fatal(1, "stale result became visible on the issue edge");
        report_result(2, 1, 32'd88);
        if (!random_access_completed) $fatal(1, "successful access point was not recorded");
        command_valid = 1;
        if (!command_ready) $fatal(1, "fresh dependency could not enter with completion pop");
        retire(2, FRAME_OK, 32'd88);
        command_valid = 0;
        if (slot_free != 2'b00 || !persona_command_valid || persona_command.tag != tag(3))
            $fatal(1, "concurrent admission lost the next command or the previous output lease");
        persona_command_ready = 1;
        tick();
        persona_command_ready = 0;
        release_tag(tag(2), 1);
        report_result(3, 0, 32'd89);
        publish_fence(tag(3));
        retire(3, FRAME_OK, 32'd89);
        release_tag(tag(3), 1);
        if (!stream_idle) $fatal(1, "matching release left a live slot");

        form(4, 0);
        submit();
        form(5, 0);
        submit();
        form(6, 0);
        if (command_ready || slot_free != 2'b00) $fatal(1, "overwrote an admitted slot");
        repeat (3) begin
            if (!persona_command_valid || persona_command.tag != tag(4) || force_keyframe)
                $fatal(1, "first issue changed under backpressure");
            tick();
        end
        persona_command_ready = 1;
        tick();
        if (!persona_command_valid || persona_command.tag != tag(5))
            $fatal(1, "second descriptor lost or reordered");
        tick();
        persona_command_ready = 0;
        report_result(5, 0, 32'd105);
        publish_fence(tag(5));
        if (completion_valid) $fatal(1, "younger slot published ahead of older work");
        report_result(4, 0, 32'd104);
        publish_fence({32'd6, stream_epoch, 32'd4});
        if (completion_valid) $fatal(1, "stale generation fence published output");
        publish_fence(tag(4));
        retire(4, FRAME_OK, 32'd104);
        retire(5, FRAME_OK, 32'd105);
        if (slot_free != 0) $fatal(1, "descriptor retirement prematurely freed a leased slot");
        release_tag({persona_epoch, stream_epoch + 32'd1, 32'd5}, 0);
        release_tag(tag(5), 1);
        if (slot_free != 2'b10) $fatal(1, "second release altered the first slot");

        // The free parity can be reused while the old lease is still held.
        form(7, 0);
        command.output_address = 64'hb40000;
        submit();
        retire(7, BAD_BUFFER, 0);
        form(9, 0);
        submit();
        persona_command_ready = 1;
        tick();
        persona_command_ready = 0;
        publish_fence(tag(9));
        report_result(9, 0, 32'd65537);
        retire(9, BAD_RESULT, 0);
        release_tag(tag(9), 1);
        if (slot_free != 2'b10) $fatal(1, "bad result affected its peer lease");

        form(11, 0);
        submit();
        persona_command_ready = 1;
        tick();
        persona_command_ready = 0;
        report_result(11, 0, 32'd123);
        publish_fence(tag(11));
        release_tag(tag(11), 0);
        completion_ready = 1;
        host_release_tag = tag(11);
        host_release_valid = 1;
        #1;
        if (!completion_valid || completion.tag != tag(11) || !persona_release_valid)
            $fatal(1, "same-cycle completion and release were not qualified");
        tick();
        completion_ready = 0;
        host_release_valid = 0;
        if (slot_free != 2'b10) $fatal(1, "same-cycle release failed or affected its peer lease");

        // Drain requires both local ownership and backend idle.
        stream_backend_idle = 0;
        stream_reset_valid = 1;
        tick();
        stream_reset_valid = 0;
        release_tag(tag(4), 1);
        repeat (2) tick();
        if (stream_epoch != 0 || command_ready) $fatal(1, "stream epoch advanced before backend drained");
        stream_backend_idle = 1;
        tick();
        if (stream_epoch != 1 || !stream_reset_done || !stream_idle) $fatal(1, "stream reset did not retire");
        form(0, 0);
        submit();
        retire(0, NEED_RANDOM_ACCESS, 0);
        if (!range_checks_passed) $fatal(1, "high-address range test was incomplete");
        $display("PASS two-slot admission, address bounds, fenced in-order publication, leases and stream reset");
        $finish;
    end
endmodule

module frame_gate_two_slots_limits (input logic clk, output logic passed = 0);
    import hawkeye_frame_pkg::*;

    localparam logic [63:0] INPUT_BASE = 64'hffff_ffff_ffff_ff00;
    localparam logic [63:0] OUTPUT_BASE = 64'hffff_ffff_ffff_ffe0;
    logic reset_n = 0, command_valid = 0, command_ready;
    logic completion_valid, completion_ready = 0, persona_command_valid;
    logic stream_reset_ready;
    frame_command_t command;
    frame_completion_t completion;

    frame_gate_two_slots #(.INPUT_BASE(INPUT_BASE), .OUTPUT_BASE(OUTPUT_BASE), .SLOT_STRIDE(64'h100),
                           .INPUT_BYTES(64'h400), .OUTPUT_BYTES(64'h400)) dut (
        .clk, .reset_n, .admission_open(1'b1), .persona_epoch(32'd3), .persona_random_access_required(1'b1),
        .random_access_completed(), .stream_reset_valid(1'b0), .stream_reset_ready, .stream_reset_done(),
        .stream_epoch(), .stream_backend_idle(1'b1), .stream_idle(), .slot_free(),
        .command, .command_valid, .command_ready, .persona_command(), .persona_command_valid,
        .persona_command_ready(1'b0), .force_keyframe(), .persona_result(persona_result_t'('0)), .persona_result_valid(1'b0),
        .fence_tag(frame_tag_t'('0)), .fence_valid(1'b0), .completion, .completion_valid, .completion_ready,
        .host_release_tag(frame_tag_t'('0)), .host_release_valid(1'b0), .persona_release_tag(), .persona_release_valid()
    );

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic submit(input logic [31:0] seq, input logic [63:0] input_address, output_address,
                          input logic [31:0] length, capacity, input logic reject);
        command.tag = {32'd3, 32'd0, seq};
        command.input_address = input_address;
        command.output_address = output_address;
        command.input_length = length;
        command.output_capacity = capacity;
        command.random_access = 1;
        command_valid = 1;
        #1;
        if (!command_ready) $fatal(1, "range test could not submit command %0d", seq);
        tick();
        command_valid = 0;
        if (reject) begin
            if (!completion_valid || completion.status != BAD_BUFFER || persona_command_valid)
                $fatal(1, "address overflow escaped the admission gate for command %0d", seq);
            completion_ready = 1;
            tick();
            completion_ready = 0;
        end else if (!persona_command_valid) $fatal(1, "range guard rejected a legal high address");
    endtask

    initial begin
        command = '0;
        tick();
        if (stream_reset_ready) $fatal(1, "claimed to accept stream reset during module reset");
        reset_n = 1;
        tick();
        submit(0, INPUT_BASE, OUTPUT_BASE, 256, 8, 1);
        submit(2, INPUT_BASE, OUTPUT_BASE, 8, 64, 1);
        submit(3, 64'h00, 64'he0, 8, 8, 1);
        submit(4, INPUT_BASE, OUTPUT_BASE, 8, 8, 0);
        passed = 1;
    end
endmodule
