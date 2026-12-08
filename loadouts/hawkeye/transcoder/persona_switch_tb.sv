`timescale 1ns/1ps

module persona_switch_tb;
    localparam logic [255:0] BASE_ID = 256'h5b23;
    logic clk = 0;
    logic reset_n = 0;
    always #5 clk = ~clk;

    logic swap_valid = 0;
    logic swap_ready;
    logic [255:0] swap_base_id = BASE_ID;
    logic [31:0] swap_interface_version = 1;
    logic [31:0] swap_persona_id = 0;
    logic swap_image_verified = 1;
    logic [1:0] stream_idle = 2'b11;
    logic memory_idle = 1;
    logic dma_idle = 1;
    logic fences_idle = 1;
    logic admission_open;
    logic [1:0] random_access_completed = 0;
    logic [1:0] random_access_required;
    logic isolated;
    logic persona_reset;
    logic load_valid;
    logic load_ready = 0;
    logic [31:0] load_persona_id;
    logic load_result_valid = 0;
    logic load_result_ready;
    logic load_succeeded = 0;
    logic identity_valid = 0;
    logic [31:0] identity_persona_id = 0;
    logic [31:0] completion_generation = 0;
    logic completion_generation_current;
    logic [31:0] generation;
    logic [31:0] running_persona_id;
    logic [3:0] control_state;
    logic [2:0] control_status;

    persona_switch #(.BASE_ID(BASE_ID)) dut (.*);

    task automatic tick;
        @(posedge clk);
        @(negedge clk);
        if ((^control_state) === 1'bx || (^control_status) === 1'bx)
            $fatal(1, "static control state unavailable");
        if (isolated && (admission_open || completion_generation_current))
            $fatal(1, "persona transactions crossed isolation");
        if (load_valid && (!isolated || !persona_reset))
            $fatal(1, "load requested without isolation and reset");
    endtask

    task automatic request_swap(input logic [31:0] id);
        if (!swap_ready) $fatal(1, "controller refused swap request");
        swap_persona_id = id;
        swap_valid = 1;
        #1;
        if (admission_open) $fatal(1, "admission still open on swap edge");
        tick();
        swap_valid = 0;
    endtask

    task automatic return_load_result(input logic [31:0] id, input logic success);
        if (!load_valid || load_persona_id != id)
            $fatal(1, "expected load for persona %0d", id);
        repeat (2) tick();
        if (!load_valid || load_persona_id != id)
            $fatal(1, "load request changed while backpressured");
        load_ready = 1;
        tick();
        load_ready = 0;
        if (!load_result_ready) $fatal(1, "loader result channel closed");
        repeat (3) tick();
        load_succeeded = success;
        load_result_valid = 1;
        tick();
        load_result_valid = 0;
    endtask

    task automatic report_identity(input logic [31:0] id);
        if (!isolated || !persona_reset)
            $fatal(1, "missing reset after image reload");
        tick();
        if (!isolated || persona_reset)
            $fatal(1, "verification must run with persona reset released");
        identity_persona_id = id;
        identity_valid = 1;
        tick();
        identity_valid = 0;
    endtask

    task automatic check_running(input logic [31:0] id, input logic [31:0] epoch);
        if (!admission_open || isolated || control_status != 1 ||
            running_persona_id != id || generation != epoch || random_access_required != 2'b11)
            $fatal(1, "persona %0d did not restart at generation %0d", id, epoch);
        if (completion_generation_current)
            $fatal(1, "previous generation accepted after restarting");
    endtask

    task automatic emit_first_keyframes;
        if (random_access_required != 2'b11)
            $fatal(1, "streams did not independently request random access");
        random_access_completed = 2'b01;
        tick();
        if (random_access_required != 2'b10)
            $fatal(1, "stream A released the random-access gate for stream B");
        random_access_completed = 2'b10;
        tick();
        random_access_completed = 0;
        completion_generation = generation;
        tick();
        if (random_access_required != 0 || !completion_generation_current)
            $fatal(1, "fresh modeled keyframe completions unavailable");
    endtask

    time last_output_a;
    time last_output_b;

    initial begin
        tick();
        reset_n = 1;
        report_identity(1);
        check_running(1, 1);
        emit_first_keyframes();

        stream_idle = 0;
        memory_idle = 0;
        dma_idle = 0;
        fences_idle = 0;
        request_swap(2);
        stream_idle = 2'b01;
        tick();
        if (isolated || !completion_generation_current || load_valid)
            $fatal(1, "old persona isolated before both streams drained");
        stream_idle = 2'b11;
        memory_idle = 1;
        tick();
        if (isolated) $fatal(1, "isolated with outstanding DMA and fences");
        dma_idle = 1;
        tick();
        if (isolated) $fatal(1, "isolated with outstanding completion fence");
        last_output_a = $time;
        fences_idle = 1;
        tick();
        return_load_result(2, 1);
        report_identity(2);
        check_running(2, 2);
        emit_first_keyframes();
        $display("A_TO_B_MODELED_LAST_OUTPUT_TO_FIRST_KEYFRAME_NS=%0d", $time - last_output_a);

        last_output_b = $time;
        request_swap(1);
        tick();
        return_load_result(1, 1);
        report_identity(1);
        check_running(1, 3);
        emit_first_keyframes();
        $display("B_TO_A_MODELED_LAST_OUTPUT_TO_FIRST_KEYFRAME_NS=%0d", $time - last_output_b);

        swap_base_id = BASE_ID ^ 1;
        request_swap(2);
        tick();
        if (!admission_open || isolated || load_valid || control_status != 2 || generation != 3)
            $fatal(1, "wrong-base image disturbed active persona");
        swap_base_id = BASE_ID;
        swap_interface_version = 2;
        request_swap(2);
        tick();
        if (!admission_open || isolated || load_valid || control_status != 2)
            $fatal(1, "wrong interface version accepted");
        swap_interface_version = 1;

        request_swap(2);
        tick();
        return_load_result(2, 0);
        if (!isolated || control_status != 3 || generation != 3 || !swap_ready)
            $fatal(1, "failed load left isolation or prevented recovery");
        swap_image_verified = 0;
        request_swap(1);
        tick();
        if (!isolated || control_status != 2 || load_valid)
            $fatal(1, "unverified recovery image accepted");
        swap_image_verified = 1;

        request_swap(2);
        return_load_result(2, 1);
        report_identity(1);
        if (!isolated || control_status != 4 || generation != 3 || !swap_ready)
            $fatal(1, "wrong identity left isolation or prevented recovery");
        request_swap(2);
        return_load_result(2, 1);
        report_identity(2);
        check_running(2, 4);
        emit_first_keyframes();
        $display("PERSONA_SWITCH: PASS");
        $finish;
    end

    initial begin
        #2000;
        $fatal(1, "persona switch test timed out");
    end
endmodule
