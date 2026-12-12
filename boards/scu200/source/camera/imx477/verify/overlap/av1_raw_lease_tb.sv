`timescale 1ns/1ps
module av1_raw_lease_tb;
    logic clk=0, reset=1;
    always #5 clk=~clk;
    logic pixel_valid=0;
    logic [1:0] pixel_plane=0;
    logic [10:0] pixel_x=0, pixel_y=0;
    logic [31:0] pixel_data=0;
    logic frame_valid=0, frame_good=1;
    logic [63:0] frame_id=0, frame_capture_ticks=0;
    logic capture_open, pixel_ready, frame_ready;
    logic prepared_valid, prepared_good, prepared_slot, prepared_ready=0;
    logic [63:0] prepared_base, prepared_frame_id;
    logic [63:0] picture_frame_id, picture_capture_ticks;
    logic result_valid=0, result_good=1;
    logic raw_release_valid=0, raw_release_slot=0, raw_release_good=1;
    logic [63:0] raw_release_frame_id;
    logic raw_release_ready, raw_lease_error;
    logic write_valid, write_flush;
    logic [63:0] write_address;
    logic [31:0] write_word;
    logic write_ready=1, write_idle=1, memory_error=0;
    av1_dual_source_capture #(.TRACK_RAW_LEASE(1)) dut (.*);

    task automatic finish_source(input logic [63:0] id);
        wait(frame_ready);
        @(negedge clk);
        force dut.y_words = 522240;
        force dut.u_words = 130560;
        force dut.v_words = 130560;
        frame_id=id;
        frame_capture_ticks=id*10;
        frame_valid=1;
        @(negedge clk);
        frame_valid=0;
        release dut.y_words; release dut.u_words; release dut.v_words;
    endtask

    task automatic start_encode(input logic slot, input logic [63:0] id);
        wait(prepared_valid);
        @(negedge clk);
        if (!prepared_good || prepared_slot != slot || prepared_frame_id != id)
            $fatal(1, "bad source descriptor");
        prepared_ready=1;
        @(negedge clk);
        prepared_ready=0;
        if (picture_frame_id != id || picture_capture_ticks != id*10)
            $fatal(1, "bad picture metadata");
    endtask

    initial begin
        repeat(3) @(negedge clk);
        reset=0;
        finish_source(100);
        start_encode(0,100);
        finish_source(101);
        if (picture_frame_id != 100 || prepared_valid)
            $fatal(1, "A mutated while B filled");
        result_valid=1;
        @(negedge clk);
        result_valid=0;
        start_encode(1,101);
        repeat(2) @(negedge clk);
        if (capture_open) $fatal(1, "old bank reused before DMA fence");
        raw_release_valid=1;
        raw_release_slot=0;
        raw_release_frame_id=100;
        @(negedge clk);
        raw_release_valid=0;
        if (raw_lease_error || !capture_open) $fatal(1, "good fence did not release bank");
        raw_release_valid=1;
        raw_release_slot=1;
        raw_release_frame_id=999;
        @(negedge clk);
        raw_release_valid=0;
        if (!raw_lease_error || capture_open) $fatal(1, "mismatched fence was not rejected");
        $display("AV1_RAW_LEASE_PASS");
        $finish;
    end
    initial begin #2000; $fatal(1, "timeout"); end
endmodule
