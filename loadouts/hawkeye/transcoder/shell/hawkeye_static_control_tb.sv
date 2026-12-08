`timescale 1ns/1ps

module hawkeye_static_control_tb;
    import hawkeye_frame_pkg::*;
    localparam logic [255:0] BASE_ID = 256'h5b23;
    localparam logic [63:0] STREAM_STRIDE = 64'h4000_0000;
    localparam logic [63:0] OUTPUT_OFFSET = 64'h00b4_0000;
    logic clk = 0, reset_n = 0;
    always #4 clk = ~clk;

    logic swap_valid = 0, swap_ready, swap_image_verified = 1;
    logic [255:0] swap_base_id = BASE_ID;
    logic [31:0] swap_interface_version = 1, swap_persona_id = 0;
    logic [31:0] generation, running_persona_id;
    logic [3:0] control_state;
    logic [2:0] control_status;
    logic [1:0] stream_reset_valid = 0, stream_reset_ready, stream_reset_done;
    logic [1:0][31:0] stream_epoch;
    logic [1:0][$bits(frame_command_t)-1:0] command, persona_command;
    logic [1:0] command_valid = 0, command_ready;
    logic [1:0][$bits(frame_completion_t)-1:0] completion;
    logic [1:0] completion_valid, completion_ready = 0;
    logic isolated, persona_reset, persona_quiesce, identity_valid = 0;
    logic [31:0] identity_persona_id = 0;
    logic [1:0] persona_command_valid, persona_command_ready = 0, force_keyframe;
    logic [1:0][$bits(persona_result_t)-1:0] persona_result;
    logic [1:0] persona_result_valid = 0;
    logic [1:0] persona_idle = 2'b11;
    logic [1:0] output_release_valid = 0, persona_release_valid;
    logic [1:0][$bits(frame_tag_t)-1:0] output_release_tag, persona_release_tag;
    logic memory_idle = 1, dma_idle = 1, fences_idle = 1;
    logic [1:0] fence_valid = 0;
    logic [1:0][$bits(frame_tag_t)-1:0] fence_tag;
    logic image_start_valid, image_start_ready = 0;
    logic [31:0] image_persona_id;
    logic image_idle = 1, image_abort, image_error = 0;
    logic image_word_valid = 0, image_word_ready, image_word_last = 0;
    logic [31:0] image_word_data = 0;
    logic pr_nreset, pr_read, pr_write, pr_waitrequest;
    logic [3:0] pr_address;
    logic [31:0] pr_writedata, pr_readdata;
    logic [2:0] last_pr_status, failure_reason;
    logic crc_error = 0;
    int data_writes, start_writes, stalled_cycles;

    hawkeye_static_control #(.BASE_ID(BASE_ID), .PR_WATCHDOG_CYCLES(32)) dut (.*);
    arria10_pr_avmm_bfm bfm (
        .first_word(32'h1234_0000 | image_persona_id),
        .last_word(32'h5678_0000 | image_persona_id),
        .stuck_start(1'b0), .*
    );

    task automatic tick;
        @(posedge clk);
        @(negedge clk);
        if ($isunknown(control_state) || $isunknown(control_status) ||
            (isolated && (command_ready != 0 || persona_command_valid != 0)))
            $fatal(1, "unreadable CSRs or visible persona commands during isolation");
    endtask

    task automatic report_identity(input logic [31:0] id, input logic [31:0] epoch);
        while (!isolated || persona_reset) tick();
        identity_persona_id = id;
        identity_valid = 1;
        tick();
        identity_valid = 0;
        if (isolated || generation != epoch || running_persona_id != id || command_ready != 2'b11)
            $fatal(1, "persona %0d unavailable at epoch %0d", id, epoch);
    endtask

    function automatic frame_command_t make_frame(input logic stream, input logic [31:0] seq,
                                                   input logic [31:0] epoch, input logic random_access);
        frame_command_t frame;
        logic [63:0] base;
        base = stream ? STREAM_STRIDE : 0;
        frame = '0;
        frame.tag.persona_epoch = epoch;
        frame.tag.stream_epoch = stream_epoch[stream];
        frame.tag.sequence_id = seq;
        frame.input_buffer = 32'h100 + {31'b0, stream};
        frame.output_buffer = 32'h200 + {31'b0, stream};
        frame.input_address = base + 64'h1000;
        frame.output_address = base + OUTPUT_OFFSET + 64'h1000;
        frame.input_length = stream ? 32'd700 : 32'd500;
        frame.output_capacity = 32'd1000;
        frame.pts = seq * 3000 + (stream ? 200 : 0);
        frame.dts = frame.pts - 100;
        frame.random_access = random_access;
        return frame;
    endfunction

    task automatic begin_both_frames(input logic [31:0] seq, input logic first_keyframe);
        if (command_ready != 2'b11)
            $fatal(1, "both descriptor lanes should be ready");
        command[0] = make_frame(0, seq, generation, first_keyframe);
        command[1] = make_frame(1, seq, generation, first_keyframe);
        command_valid = 2'b11;
        tick();
        command_valid = 0;
        if (persona_command_valid != 2'b11 || persona_command !== command || force_keyframe != {2{first_keyframe}})
            $fatal(1, "packed command order or keyframe request mismatch");
        persona_command_ready = 2'b11;
        tick();
        persona_command_ready = 0;
        persona_idle = 2'b00;
    endtask

    task automatic release_output(input int stream, input logic [31:0] epoch, input logic accepted);
        frame_command_t submitted;
        frame_tag_t tag;
        submitted = command[stream];
        tag = submitted.tag;
        tag.persona_epoch = epoch;
        output_release_tag[stream] = tag;
        output_release_valid[stream] = 1;
        #1;
        if (persona_release_valid[stream] != accepted || persona_release_tag[stream] !== tag)
            $fatal(1, "unexpected output lease release on stream %0d", stream);
        if (accepted)
            persona_idle[stream] = 1;
        tick();
        output_release_valid[stream] = 0;
    endtask

    task automatic return_result(input int stream, input logic [31:0] epoch, input logic keyframe);
        frame_command_t frame;
        persona_result_t response;
        frame = persona_command[stream];
        response.tag = frame.tag;
        response.tag.persona_epoch = epoch;
        response.output_length = stream == 0 ? 32'd313 : 32'd417;
        response.status = FRAME_OK;
        response.keyframe = keyframe;
        persona_result[stream] = response;
        persona_result_valid[stream] = 1;
        tick();
        persona_result_valid[stream] = 0;
    endtask

    task automatic return_fence(input int stream, input logic [31:0] epoch);
        frame_command_t frame;
        frame_tag_t tag;
        frame = persona_command[stream];
        tag = frame.tag;
        tag.persona_epoch = epoch;
        fence_tag[stream] = tag;
        fence_valid[stream] = 1;
        tick();
        fence_valid[stream] = 0;
    endtask

    task automatic retire(input int stream, input logic keyframe);
        frame_command_t submitted;
        frame_completion_t received;
        submitted = command[stream];
        received = completion[stream];
        if (!completion_valid[stream] || received.tag !== submitted.tag || received.status != FRAME_OK ||
            received.output_length != (stream == 0 ? 32'd313 : 32'd417) || received.keyframe != keyframe ||
            received.pts != submitted.pts || received.dts != submitted.dts || received.output_buffer != submitted.output_buffer)
            $fatal(1, "completion mismatch on stream %0d", stream);
        completion_ready[stream] = 1;
        tick();
        completion_ready[stream] = 0;
    endtask

    task automatic request_swap(input logic [31:0] id);
        if (!swap_ready)
            $fatal(1, "static CSR should accept swap request");
        swap_persona_id = id;
        swap_valid = 1;
        #1;
        if (command_ready != 0)
            $fatal(1, "descriptors admitted on a swap request");
        tick();
        swap_valid = 0;
    endtask

    task automatic send_word(input logic [31:0] word, input logic last);
        image_word_data = word;
        image_word_last = last;
        image_word_valid = 1;
        do @(posedge clk); while (!image_word_ready);
        @(negedge clk);
        image_word_valid = 0;
        if (last)
            image_idle = 1;
    endtask

    task automatic send_image(input logic [31:0] id);
        while (!image_start_valid) tick();
        repeat (3) begin
            if (!image_start_valid || image_persona_id != id || !isolated || !persona_reset || pr_read || pr_write)
                $fatal(1, "image source backpressure violated isolation or held request");
            tick();
        end
        image_start_ready = 1;
        tick();
        image_start_ready = 0;
        image_idle = 0;
        send_word(32'h1234_0000 | id, 0);
        send_word(32'h5678_0000 | id, 1);
    endtask

    time last_output;
    time settled_b;
    initial begin
        tick();
        reset_n = 1;
        report_identity(1, 1);
        begin_both_frames(1, 1);
        memory_idle = 0;
        dma_idle = 0;
        fences_idle = 0;
        request_swap(2);
        stream_reset_valid[1] = 1;
        tick();
        stream_reset_valid[1] = 0;
        return_result(0, 1, 1);
        return_result(1, 1, 1);
        return_fence(0, 1);
        retire(0, 1);
        release_output(0, 1, 1);
        return_fence(1, 0);
        if (isolated || completion_valid[1] || image_start_valid)
            $fatal(1, "stale fence released stream B or PR isolation happened too early");
        return_fence(1, 1);
        repeat (3) tick();
        if (isolated || image_start_valid)
            $fatal(1, "PR isolated before host consumed B's completion");
        retire(1, 1);
        last_output = $time;
        memory_idle = 1;
        tick();
        dma_idle = 1;
        tick();
        if (isolated)
            $fatal(1, "PR isolated before static completion fences retired");
        fences_idle = 1;
        tick();
        if (isolated || !persona_quiesce || stream_epoch[1] != 0 || stream_reset_done[1])
            $fatal(1, "PR may quiesce after frame drain but must wait for the output lease");
        release_output(1, 0, 0);
        if (isolated)
            $fatal(1, "PR isolated on a stale release");
        release_output(1, 1, 1);
        if (stream_epoch[1] != 1 || stream_epoch[0] != 0 || !stream_reset_done[1])
            $fatal(1, "the previous epoch's host release could not finish the pending stream-local reset");
        send_image(2);
        report_identity(2, 2);

        begin_both_frames(1, 1);
        return_result(1, 1, 1);
        return_fence(1, 1);
        if (completion_valid[1])
            $fatal(1, "old generation published a completion after B boot");
        for (int stream = 0; stream < 2; stream++) begin
            return_result(stream, 2, 1);
            return_fence(stream, 2);
            retire(stream, 1);
            release_output(stream, 2, 1);
        end
        settled_b = $time;
        $display("A_TO_B_OFFLINE_LAST_OUTPUT_TO_BOTH_KEYFRAMES_NS=%0d", settled_b - last_output);

        swap_interface_version = 2;
        request_swap(1);
        tick();
        if (isolated || control_status != 2 || generation != 2 || start_writes != 1)
            $fatal(1, "unmatched interface version reached PR writes");
        swap_interface_version = 1;
        swap_base_id = BASE_ID ^ 1;
        request_swap(1);
        tick();
        if (isolated || control_status != 2 || generation != 2 || start_writes != 1)
            $fatal(1, "unmatched base ID reached PR writes");
        swap_base_id = BASE_ID;

        crc_error = 1;
        request_swap(1);
        send_image(1);
        while (control_status == 0) tick();
        if (!isolated || control_status != 3 || generation != 2 || last_pr_status != 2 || failure_reason != 2)
            $fatal(1, "CRC error did not retain static isolation and prior generation");
        swap_image_verified = 0;
        request_swap(1);
        tick();
        if (!isolated || control_status != 2 || start_writes != 2)
            $fatal(1, "unverified recovery reached PR writes");
        swap_image_verified = 1;
        crc_error = 0;
        request_swap(1);
        send_image(1);
        report_identity(1, 3);
        begin_both_frames(1, 1);
        for (int stream = 0; stream < 2; stream++) begin
            return_result(stream, 3, 1);
            return_fence(stream, 3);
            retire(stream, 1);
            release_output(stream, 3, 1);
        end
        if (start_writes != 3 || stalled_cycles == 0)
            $fatal(1, "unexpected PR transactions or missing Avalon backpressure");
        $display("HAWKEYE_STATIC_CONTROL_PASS epochs=%0d PR starts=%0d Avalon stall cycles=%0d",
                 generation, start_writes, stalled_cycles);
        $finish;
    end

    initial begin
        #10000;
        $fatal(1, "static control integration regression timed out");
    end
endmodule
