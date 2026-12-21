`timescale 1ns/1ps
module launch_gate_tb;
    localparam int WIDTH = 321;
    logic clk = 0, reset_n = 0, calibrated = 0;
    always #2.5 clk = !clk;
    logic input_valid = 0, input_ready, output_valid, output_ready, empty;
    logic native_ready = 0, native_read, native_write;
    logic [WIDTH-1:0] input_payload = 0, output_payload;
    wire command_write = output_payload[WIDTH-1];

    hawkeye_pr_read_buffer #(.WIDTH(WIDTH), .PARITY_STORAGE(1'b1), .PREFILL_FREE_SLOT(1'b1)) command_queue (
        .clk, .reset_n, .input_valid, .input_ready, .input_payload,
        .output_valid, .output_ready, .output_payload, .empty
    );
    hawkeye_native_launch_gate gate (
        .clk, .calibrated, .command_valid(output_valid), .command_write, .native_ready,
        .command_ready(output_ready), .native_read, .native_write
    );

    localparam int COUNT = 9;
    logic [WIDTH-1:0] expected [COUNT];
    int accepted = 0, launched = 0, stalled = 0;
    logic hold = 0;
    logic [WIDTH-1:0] held;
    logic was_write;

    always @(posedge clk) begin
        if (reset_n) begin
            if (!calibrated && (native_read || native_write || output_ready))
                $fatal(1,"unqualified command escaped to the hard IP");
            if (input_valid && input_ready) accepted <= accepted + 1;
            if (native_read || native_write) begin
                if (!output_valid || native_read == native_write || command_write != native_write)
                    $fatal(1,"lost command identity");
                if (output_payload !== expected[launched])
                    $fatal(1,"native command %d changed or arrived out of order",launched);
                if (native_ready) launched <= launched + 1;
                else stalled <= stalled + 1;
            end
            if (hold && calibrated && (native_read || native_write) &&
                (output_payload !== held || native_write != was_write))
                $fatal(1,"payload changed during a launch stall");
            if (output_valid && output_ready && !(native_read || native_write))
                $fatal(1,"queue advanced without a valid native command");
            hold <= (native_read || native_write) && !native_ready;
            held <= output_payload;
            was_write <= native_write;
        end
    end

    task automatic offer(input int index);
        input_payload = expected[index];
        input_valid = 1;
        do @(posedge clk); while (!input_ready);
        @(negedge clk);
        input_valid = 0;
    endtask

    task automatic assert_blocked;
        #0.1;
        if (native_read || native_write || output_ready)
            $fatal(1,"requests must disable without a clock edge");
    endtask

    task automatic regain_permit;
        calibrated = 1;
        @(negedge clk);
        if (native_read || native_write || output_ready) $fatal(1,"early permit");
        @(negedge clk);
    endtask

    initial begin
        for (int index = 0; index < COUNT; index++)
            expected[index] = {1'(index%2), 288'hb3a081f47850dd973c9aaa2232ddcb4421cc64f0862f11aae7fabe7e, 32'(index*19+42)};
        repeat (2) @(negedge clk);
        reset_n = 1;
        offer(0);
        offer(1);
        if (empty || input_ready) $fatal(1,"two queue credits weren't used");
        assert_blocked();
        regain_permit();
        if (!native_read || native_write) $fatal(1,"read launch not enabled");
        repeat(3) @(negedge clk);
        #1;
        calibrated = 0;
        assert_blocked();
        native_ready = 1;
        repeat(3) @(negedge clk);
        if (empty || launched != 0 || !output_valid) $fatal(1,"queued read disappeared on calibration loss");
        calibrated = 1;
        @(negedge clk);
        calibrated = 0;
        assert_blocked();
        repeat(2) @(negedge clk);
        if (launched != 0) $fatal(1,"one-cycle calibration pulse launched traffic");
        native_ready = 0;
        regain_permit();
        native_ready = 1;
        @(negedge clk);
        native_ready = 0;
        if (!native_write || native_read || launched != 1) $fatal(1,"queued write lost after first recovery");
        #1;
        calibrated = 0;
        assert_blocked();
        offer(2);
        if (launched != 1) $fatal(1,"write launched during second calibration loss");
        regain_permit();
        native_ready = 1;
        for (int index = 3; index < COUNT; index++) offer(index);
        wait (launched == COUNT);
        @(negedge clk);
        if (!empty || accepted != COUNT || stalled < 3)
            $fatal(1,"bad final drain accepted=%d launched=%d stalled=%d",accepted,launched,stalled);
        $display("PHY_LAUNCH_PERMIT_PASS commands=%d stalled=%d losses=2 ready_pulse_suppressed=1 uses_two_credits=1",launched,stalled);
        $finish;
    end

    initial begin
        #2500;
        $fatal(1,"launch permit regression timeout");
    end
endmodule
