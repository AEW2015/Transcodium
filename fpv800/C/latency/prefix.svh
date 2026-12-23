        // A prefix never sees a sample, predictor, check or stale tile word.
        // The true payload requires a validated full input and a drained lane.
        if (prefix_active || !frame_ok || !run) begin
            out_data = 64'd0;
            out_valid = run && first_ok && prefix_active;
            out_last = 0;
            out_key = 0;
        end
