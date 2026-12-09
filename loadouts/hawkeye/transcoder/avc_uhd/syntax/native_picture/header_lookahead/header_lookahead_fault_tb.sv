module header_lookahead_fault_tb;
    logic clk = 0;
    logic rst = 1;
    logic event_valid, event_ready, pixels_valid, pixels_error, entropy_done, entropy_end_of_slice;
    logic recon_idle, chroma_empty, pending, retire_ready;
    logic abort_lookahead, latched_lookahead_fault, queue_flush, done_valid, done_error, end_of_slice, reset_retired_owners;
    logic [7:0] slice_epoch;
    logic [15:0] pixel_cursor;

    header_lookahead_fault_seam dut (
        .clk, .rst, .event_valid, .event_ready, .pixels_valid, .pixels_error,
        .syntax_fault(1'b0), .join_fault(1'b0), .bad_termination(1'b0), .bad_syntax_response(1'b0),
        .entropy_done, .entropy_error(1'b0), .entropy_end_of_slice, .recon_idle, .chroma_empty,
        .first_mb(16'd12000), .pending, .retire_ready,
        .abort_lookahead, .latched_lookahead_fault, .queue_flush, .done_valid, .done_error,
        .end_of_slice, .reset_retired_owners, .slice_epoch, .pixel_cursor
    );

    task automatic tick();
        #1;
        clk = 1;
        #1;
        clk = 0;
        #1;
    endtask

    task automatic new_slice();
        event_valid = 1;
        event_ready = 1;
        tick();
        event_valid = 0;
        event_ready = 0;
        #1;
    endtask

    initial begin
        event_valid = 0;
        event_ready = 0;
        pixels_valid = 0;
        pixels_error = 0;
        entropy_done = 0;
        entropy_end_of_slice = 0;
        recon_idle = 0;
        chroma_empty = 0;
        pending = 0;
        retire_ready = 0;
        tick();
        rst = 0;
        new_slice();
        if (slice_epoch != 1 || pixel_cursor != 12000 || abort_lookahead) $fatal(1, "incorrect initial slice owner");
        pending = 1;
        retire_ready = 1;
        tick();
        pending = 0;
        retire_ready = 0;
        if (pixel_cursor != 12001) $fatal(1, "pixel owner did not retire exactly once");

        // Positive CABAC termination already happened. The older pixel owner
        // fails during DRAIN and its fault disappears from the input next edge.
        entropy_end_of_slice = 1;
        pixels_valid = 1;
        pixels_error = 1;
        #1;
        if (!abort_lookahead || !queue_flush || !done_error || done_valid || end_of_slice || reset_retired_owners)
            $fatal(1, "DRAIN error did not mask the positive arithmetic result");
        tick();
        pixels_valid = 0;
        pixels_error = 0;
        entropy_done = 1;
        #1;
        if (!latched_lookahead_fault || !reset_retired_owners || done_valid || !done_error || end_of_slice)
            $fatal(1, "late error did not persist until the old owner resets");
        recon_idle = 1;
        #1;
        if (done_valid) $fatal(1, "published error before the chroma queue cleared");
        chroma_empty = 1;
        repeat (3) begin
            #1;
            if (!done_valid || !done_error || end_of_slice || !reset_retired_owners)
                $fatal(1, "stalled error result lost its fault or attempted success");
            tick();
        end

        entropy_done = 0;
        entropy_end_of_slice = 0;
        new_slice();
        if (abort_lookahead || reset_retired_owners || slice_epoch != 2 || pixel_cursor != 12000)
            $fatal(1, "new epoch retained the old error or row cursor");
        entropy_done = 1;
        entropy_end_of_slice = 1;
        #1;
        if (!done_valid || done_error || !end_of_slice) $fatal(1, "clean completion did not recover");

        // An error on the same edge as an otherwise admissible DONE must win
        // even before the sticky flop updates.
        pixels_valid = 1;
        pixels_error = 1;
        #1;
        if (!done_valid || !done_error || end_of_slice || !queue_flush || latched_lookahead_fault)
            $fatal(1, "same-edge error did not suppress success");
        $display("NATIVE_LATE_FAULT_SEAM_PASS drain_fault stalled_error chroma_barrier recovery same_edge_done");
        $finish;
    end
endmodule
