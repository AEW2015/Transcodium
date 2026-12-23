    always_ff @(posedge clk) begin
        if (reset || fault || bad || (out_valid && out_ready && out_last)) begin
            first_ok <= 0; frame_ok <= 0; prefix_left <= 0;
        end else if (frame_valid && frame_ready) begin
            first_ok <= 0; frame_ok <= 0; prefix_left <= prefix_words[15:0];
        end else begin
            // Descriptor errors, unsupported profiles, invalid reference
            // state and any prior malformed sample stop accept through run.
            if (accept && state == INPUT_FRAME && blk == 0 &&
                word_index == end_of_record && !host_last && !invalid &&
                (is_sample || host_data == 32'h80808080))
                first_ok <= 1;
            if (prefix_active && out_valid && out_ready) prefix_left <= prefix_left-1'b1;
            if (state == DRAIN && run && first_ok && !lane_reset && drained &&
                complete && !invalid && byte_valid && byte_last &&
                !byte_abort && len < 8192 && total == 783360)
                frame_ok <= 1;
        end
    end
    always_ff @(posedge clk) if (!reset && out_valid) begin
        if (!first_ok || !run) $fatal(1,"early offer");
        if (prefix_active && (out_data != 0 || out_key || out_last)) $fatal(1,"nonzero prefix");
        if (!prefix_active && !frame_ok) $fatal(1,"early tile");
    end
