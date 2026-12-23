    // Simulation sweep parameters. Never enabled in the board source tree.
    integer pad_words, prefix_words;
    initial begin
        if (!$value$plusargs("pad=%d",pad_words) || pad_words < 0 || pad_words > 128)
            $fatal(1,"bad interleave");
        if (!$value$plusargs("prefix=%d",prefix_words) || (prefix_words != 0 && prefix_words != 61440))
            $fatal(1,"bad output reservation");
    end
    logic [7:0] word_index;
    wire is_sample = word_index < 96;
    wire [7:0] end_of_record = 8'd95 + pad_words[7:0];
    logic first_ok, frame_ok;
    logic [15:0] prefix_left;
    wire prefix_active = prefix_left != 0;
