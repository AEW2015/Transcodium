    // Let the encoder consume an early certified stripe, then corrupt one
    // later write response at the scaler-side AXI interface.
    bit watch_provisional_failure, inject_scaler_bresp, source_fault_seen;
    always @(posedge clk_125m) if (watch_provisional_failure) begin
        if (dut.codec_region.codec.stage.source.byte_valid ||
            dut.codec_region.codec.stage.source.lease_released)
            $fatal(1, "unconfirmed scaler surface published bytes or released its lease");
        if (dut.codec_region.codec.stage.source.done_valid &&
            dut.codec_region.codec.stage.source.done_status == 8'hf2)
            source_fault_seen = 1;
    end

    task automatic reject_provisional_surface;
        logic [COMPLETION_WORDS*32-1:0] words;
        frame_completion_t result;
        logic [31:0] value;
        int earlier_posts;

        earlier_posts = payload_posts;
        watch_provisional_failure = 1;
        start_upload(0);
        do bar_read(32'h440, value); while (!value[1]);
        fence_upload(0);
        stage_frame(0);
        do transact(0, 8'h68, 0, 0, value); while (!value[0] || value[2]);
        transact(1, 8'h60, 1, 0, value);

        wait (dut.codec_region.codec.stage.read_started);
        @(negedge clk_125m);
        inject_scaler_bresp = 1;
        do @(posedge clk_125m); while (!dut.codec_region.codec.stage.source.source.packet.writer.response);
        if (!dut.codec_region.codec.stage.source.source.packet.writer.bad_response)
            $fatal(1, "the deliberate AXI fault did not reach the scaler writer");
        @(negedge clk_125m);
        inject_scaler_bresp = 0;

        do begin
            #20000;
            transact(0, 8'h68, 0, 0, value);
        end while (!value[4]);
        for (int word_index = 0; word_index < COMPLETION_WORDS; word_index++) begin
            transact(0, 8'h40 + 8'(word_index), 0, 0, value);
            words[32*word_index +: 32] = value;
        end
        result = words[$bits(frame_completion_t)-1:0];
        if (result.tag != {32'd1, 32'd0, 32'd0} || result.status != 8'hb2 || !source_fault_seen ||
            result.output_length != 0 || result.keyframe || payload_posts != earlier_posts)
            $fatal(1, "failed provisional surface published an invalid completion %h", result);
        $display("HAWKEYE_PROVISIONAL_SURFACE_REJECTED source=f2 completion=%02h bytes=%0d", result.status, result.output_length);
    endtask
