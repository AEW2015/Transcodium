`timescale 1ns/1ps

module frame_gate_test_port #(
    parameter logic [63:0] WINDOW = 0
) (
    input logic clk,
    input logic reset_n,
    input logic admission_open,
    input logic [31:0] persona_epoch,
    input logic persona_random_access_required,
    output logic random_access_completed,
    output logic stream_idle
);
    import hawkeye_frame_pkg::*;
    logic stream_reset_valid = 0;
    logic stream_reset_ready, stream_reset_done;
    logic stream_backend_idle = 1;
    logic [31:0] stream_epoch;
    frame_command_t command;
    logic command_valid = 0, command_ready;
    frame_command_t persona_command;
    logic persona_command_valid, persona_command_ready = 0, force_keyframe;
    persona_result_t persona_result;
    logic persona_result_valid = 0, fence_valid = 0;
    frame_tag_t fence_tag;
    frame_completion_t completion;
    logic completion_valid, completion_ready = 0;

    frame_gate #(.INPUT_BASE(WINDOW), .INPUT_END(WINDOW + 64'h200),
                 .OUTPUT_BASE(WINDOW + 64'h400), .OUTPUT_END(WINDOW + 64'h600)) gate (.*);

    task automatic tick;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic submit_frame(input int seq, input logic access_point,
                                input logic [63:0] input_address,
                                input logic [31:0] expected_epoch);
        if (!command_ready) $fatal(1, "stream %h command was blocked", WINDOW);
        command.tag.persona_epoch = persona_epoch;
        command.tag.stream_epoch = expected_epoch;
        command.tag.sequence_id = seq;
        command.input_buffer = seq + 1024;
        command.output_buffer = seq + 2048;
        command.input_address = input_address;
        command.output_address = WINDOW + 64'h480;
        command.input_length = 64;
        command.output_capacity = 128;
        command.pts = seq * 3000;
        command.dts = seq * 2900;
        command.random_access = access_point;
        command.eos = 0;
        command_valid = 1;
        tick();
        command_valid = 0;
    endtask

    task automatic accept_persona_command(input logic expected_keyframe);
        if (!persona_command_valid || force_keyframe != expected_keyframe || persona_command !== command)
            $fatal(1, "stream %h persona command mismatch", WINDOW);
        persona_command_ready = 1;
        tick();
        persona_command_ready = 0;
    endtask

    task automatic result(input int seq, input int length_bytes, input logic keyframe,
                          input logic [7:0] status);
        persona_result.tag = persona_command.tag;
        persona_result.tag.sequence_id = seq;
        persona_result.output_length = length_bytes;
        persona_result.status = status;
        persona_result.keyframe = keyframe;
        persona_result_valid = 1;
        tick();
        persona_result_valid = 0;
    endtask

    task automatic fence(input int seq);
        fence_tag = persona_command.tag;
        fence_tag.sequence_id = seq;
        fence_valid = 1;
        tick();
        fence_valid = 0;
    endtask

    task automatic check_completion(input int length_bytes, input logic keyframe, input logic [7:0] status);
        if (!completion_valid || completion.tag !== command.tag || completion.pts !== command.pts ||
            completion.dts !== command.dts || completion.output_buffer !== command.output_buffer ||
            completion.output_length != length_bytes || completion.status != status ||
            completion.keyframe != keyframe)
            $fatal(1, "stream %h completion mismatch for sequence %d", WINDOW, command.tag.sequence_id);
    endtask

    task automatic take_completion;
        if (!completion_valid) $fatal(1, "consuming absent completion");
        completion_ready = 1;
        tick();
        completion_ready = 0;
    endtask
endmodule

module frame_gate_tb;
    import hawkeye_frame_pkg::*;
    logic clk = 0;
    logic reset_n = 0;
    always #5 clk = ~clk;

    logic [1:0] stream_idle, random_access_required, random_access_completed;
    logic [31:0] generation, running_persona_id, load_persona_id;
    logic [3:0] control_state;
    logic [2:0] control_status;
    logic admission_open, isolated, persona_reset;
    logic swap_valid = 0, swap_ready;
    logic load_valid, load_ready = 0, load_result_valid = 0, load_result_ready;
    logic identity_valid = 0;
    logic [31:0] identity_persona_id = 1;

    persona_switch dut (
        .clk, .reset_n, .swap_valid, .swap_ready, .swap_base_id(256'd0),
        .swap_interface_version(32'd1), .swap_persona_id(32'd2), .swap_image_verified(1'b1),
        .stream_idle, .memory_idle(1'b1), .dma_idle(1'b1), .fences_idle(1'b1), .admission_open,
        .random_access_completed, .random_access_required, .isolated, .persona_reset, .load_valid,
        .load_ready, .load_persona_id, .load_result_valid, .load_result_ready, .load_succeeded(1'b1),
        .identity_valid, .identity_persona_id, .completion_generation(generation),
        .completion_generation_current(), .generation, .running_persona_id, .control_state, .control_status
    );

    frame_gate_test_port a (
        .clk, .reset_n, .admission_open, .persona_epoch(generation),
        .persona_random_access_required(random_access_required[0]),
        .random_access_completed(random_access_completed[0]), .stream_idle(stream_idle[0])
    );
    frame_gate_test_port #(.WINDOW(64'h1000)) b (
        .clk, .reset_n, .admission_open, .persona_epoch(generation),
        .persona_random_access_required(random_access_required[1]),
        .random_access_completed(random_access_completed[1]), .stream_idle(stream_idle[1])
    );

    task automatic tick;
        @(posedge clk);
        @(negedge clk);
    endtask

    initial begin
        tick();
        reset_n = 1;
        tick();
        identity_valid = 1;
        tick();
        identity_valid = 0;
        if (generation != 1 || !admission_open) $fatal(1, "initial persona unavailable");

        fork
            begin a.submit_frame(1, 1, 64'h80, 0); a.accept_persona_command(1); end
            begin b.submit_frame(1, 1, 64'h1080, 0); b.accept_persona_command(1); end
        join
        b.stream_backend_idle = 0;
        b.stream_reset_valid = 1;
        tick();
        b.stream_reset_valid = 0;
        b.result(1, 71, 1, FRAME_OK);
        b.fence(1);
        b.check_completion(71, 1, FRAME_OK);
        if (b.stream_reset_done || b.stream_epoch != 0) $fatal(1, "B reused its epoch before host release");

        a.result(2, 5, 1, FRAME_OK);
        a.fence(2);
        if (a.completion_valid) $fatal(1, "stale sequence published on A");
        a.result(1, 83, 1, FRAME_OK);
        if (a.completion_valid) $fatal(1, "unfenced result published on A");
        a.fence(1);
        a.check_completion(83, 1, FRAME_OK);
        a.take_completion();
        a.submit_frame(2, 0, 64'h80, 0);
        a.accept_persona_command(0);
        a.fence(2);
        a.result(2, 42, 0, FRAME_OK);
        tick();
        a.check_completion(42, 0, FRAME_OK);
        a.take_completion();
        b.check_completion(71, 1, FRAME_OK);
        b.take_completion();
        tick();
        if (b.stream_reset_done || b.stream_epoch != 0)
            $fatal(1, "B changed its epoch while the backend still held its output lease");
        b.stream_backend_idle = 1;
        tick();
        if (!b.stream_reset_done || b.stream_epoch != 1 || a.stream_epoch != 0)
            $fatal(1, "B reset affected A or failed to advance B epoch");

        b.submit_frame(2, 1, 64'h1080, 0);
        b.check_completion(0, 0, STALE_COMMAND);
        b.take_completion();
        b.submit_frame(2, 0, 64'h1080, 1);
        b.check_completion(0, 0, NEED_RANDOM_ACCESS);
        b.take_completion();
        b.submit_frame(3, 1, 64'h80, 1);
        b.check_completion(0, 0, BAD_BUFFER);
        b.take_completion();
        b.submit_frame(4, 1, 64'hffff_ffff_ffff_fff0, 1);
        b.check_completion(0, 0, BAD_BUFFER);
        b.take_completion();
        b.submit_frame(5, 1, 64'h1080, 1);
        b.accept_persona_command(1);
        b.result(5, 22, 0, FRAME_OK);
        b.fence(5);
        b.check_completion(0, 0, BAD_RESULT);
        b.take_completion();
        b.submit_frame(6, 1, 64'h1080, 1);
        b.accept_persona_command(1);

        if (!swap_ready) $fatal(1, "static CSR refused idle swap request");
        swap_valid = 1;
        tick();
        swap_valid = 0;
        if (a.command_ready || b.command_ready || isolated)
            $fatal(1, "PR admission stop or drain failed");
        b.result(6, 22, 1, FRAME_OK);
        b.fence(6);
        b.check_completion(22, 1, FRAME_OK);
        b.take_completion();
        tick();
        if (!load_valid || !isolated || load_persona_id != 2) $fatal(1, "PR drain did not rendezvous at loader");
        load_ready = 1;
        tick();
        load_ready = 0;
        if (!load_result_ready) $fatal(1, "PR loader cannot report completion");
        load_result_valid = 1;
        tick();
        load_result_valid = 0;
        tick();
        identity_persona_id = 2;
        identity_valid = 1;
        tick();
        identity_valid = 0;
        if (generation != 2 || running_persona_id != 2 || random_access_required != 2'b11)
            $fatal(1, "PR recovery did not re-arm both stream gates");
        a.submit_frame(1, 0, 64'h80, 0);
        a.check_completion(0, 0, NEED_RANDOM_ACCESS);
        a.take_completion();
        b.submit_frame(1, 1, 64'h1080, 1);
        b.accept_persona_command(1);
        b.result(1, 129, 1, FRAME_OK);
        b.fence(1);
        b.check_completion(0, 0, BAD_RESULT);
        b.take_completion();
        $display("FRAME_GATE: PASS");
        $finish;
    end

    initial begin
        #3000;
        $fatal(1, "stream gate test timed out");
    end
endmodule
