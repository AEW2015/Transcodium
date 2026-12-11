`timescale 1ns/1ps

module hevc_viewport_capture_tb;
    localparam int FRAMES = 3, WORDS = 3072;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic pixel_valid = 0, pixel_ready;
    logic [1:0] pixel_plane = 0;
    logic [10:0] pixel_x = 0, pixel_y = 0;
    logic [31:0] pixel_data = 0;
    logic source_valid = 0, source_good = 0, source_ready;
    logic frame_valid, frame_good, frame_ready = 0;
    logic byte_valid, byte_last, byte_ready = 0;
    logic [7:0] byte_data;
    logic complete_picture = 0;
    wire accepted_picture = source_valid && source_ready && source_good && complete_picture;
    hevc_main_viewport_capture dut (.capture_open(), .*);

    byte unsigned captured_i420[FRAMES*WORDS*4];
    int expected_bytes[FRAMES], output_file;
    int cycles = 0, unit_bytes = 0, output_frames = 0, held_clocks = 0;
    int picture_start = 0, bin_count = 0, bin_stalls = 0;
    logic prior_stall = 0, approved = 0;
    logic [8:0] prior_byte;
    always @(negedge clk) byte_ready = !reset && cycles%19 >= 5;

    always @(posedge clk) begin
        if (!reset) begin
            cycles <= cycles + 1;
            if (accepted_picture) begin
                approved <= 1;
                picture_start <= cycles;
                bin_count <= 0;
                bin_stalls <= 0;
            end
            if (dut.encoder.writer.bin_valid) begin
                if (dut.encoder.writer.bin_ready) bin_count <= bin_count + 1;
                else bin_stalls <= bin_stalls + 1;
            end
            if (byte_valid && !approved) $fatal(1,"HEVC byte escaped provisional capture");
            if (prior_stall && (!byte_valid || {byte_last,byte_data} !== prior_byte))
                $fatal(1,"HEVC changed under egress backpressure");
            prior_stall <= byte_valid && !byte_ready;
            prior_byte <= {byte_last,byte_data};
            if (byte_valid && !byte_ready) held_clocks <= held_clocks + 1;
            if (byte_valid && byte_ready) begin
                if (output_frames >= FRAMES || unit_bytes >= expected_bytes[output_frames])
                    $fatal(1,"HEVC exceeded the oracle output length");
                $fwrite(output_file,"%c",byte_data);
                if (byte_last) begin
                    if (output_frames >= FRAMES || unit_bytes+1 != expected_bytes[output_frames])
                        $fatal(1,"Wrong HEVC access-unit length frame=%0d received=%0d",output_frames,unit_bytes+1);
                    $display("HEVC_VIEWPORT_MEASURE frame=%0d cycles=%0d bins=%0d bin_stalls=%0d bytes=%0d",
                             output_frames, cycles-picture_start, bin_count, bin_stalls, unit_bytes+1);
                    output_frames <= output_frames + 1;
                    unit_bytes <= 0;
                    approved <= 0;
                end else unit_bytes <= unit_bytes + 1;
            end
        end
    end

    task automatic finish_result(input bit expected_good);
        wait (frame_valid);
        repeat (7) begin
            @(negedge clk);
            if (!frame_valid || frame_good !== expected_good || byte_valid)
                $fatal(1,"HEVC result mismatch or extra output good=%b expected=%b",frame_good,expected_good);
        end
        frame_ready = 1;
        @(negedge clk);
        frame_ready = 0;
    endtask

    task automatic send_capture_status(input bit good);
        source_valid = 1;
        source_good = good;
        do @(posedge clk); while (!source_ready);
        @(negedge clk);
        source_valid = 0;
    endtask

    task automatic replay_viewport(input int frame);
        for (int index=0; index<WORDS; index++) begin
            int word_index, sample_offset, component_base, width_in_words;
            // Permute aligned words to exercise coordinate-based storage.
            word_index = index*37 % WORDS;
            pixel_plane = word_index < 2048 ? 2'd0 : word_index < 2560 ? 2'd1 : 2'd2;
            component_base = pixel_plane == 0 ? 0 : pixel_plane == 1 ? 2048 : 2560;
            width_in_words = pixel_plane == 0 ? 32 : 16;
            pixel_y = 11'((word_index-component_base)/width_in_words);
            pixel_x = 11'(((word_index-component_base)%width_in_words)*4);
            sample_offset = (frame*WORDS+word_index)*4;
            pixel_data = {captured_i420[sample_offset+3],captured_i420[sample_offset+2],
                          captured_i420[sample_offset+1],captured_i420[sample_offset]};
            pixel_valid = 1;
            do @(posedge clk); while (!pixel_ready);
            @(negedge clk);
        end
        pixel_valid = 0;
        complete_picture = 1;
        send_capture_status(1);
        complete_picture = 0;
        finish_result(1);
    endtask

    initial begin
        int data_file, read_result;
        output_file = $fopen("viewport.265","wb");
        data_file = $fopen("expected-bytes.txt","r");
        if (!output_file || !data_file) $fatal(1,"Missing HEVC fixture or output file");
        for (int frame=0; frame<FRAMES; frame++) begin
            read_result = $fscanf(data_file,"%d",expected_bytes[frame]);
            if (read_result != 1) $fatal(1,"Missing expected access-unit size");
        end
        $fclose(data_file);
        repeat (6) @(negedge clk);
        reset = 0;
        data_file = $fopen("viewport.i420","rb");
        if (!data_file) $fatal(1,"Cannot open generated viewport stimulus");
        read_result = $fread(captured_i420,data_file);
        if (read_result != FRAMES*WORDS*4 || $fgetc(data_file) >= 0) $fatal(1,"Incomplete viewport replay");
        $fclose(data_file);
        send_capture_status(0);
        finish_result(0);
        send_capture_status(1);
        finish_result(0);
        for (int frame=0; frame<FRAMES; frame++) replay_viewport(frame);
        if (output_frames != FRAMES || unit_bytes != 0 || held_clocks == 0)
            $fatal(1,"Missing packet or backpressure coverage");
        $fclose(output_file);
        $display("HEVC_VIEWPORT_CAPTURE_XSIM_PASS frames=%0d rejected=2 held_clocks=%0d",
                 output_frames,held_clocks);
        $finish;
    end
    initial #5000000 $fatal(1,"HEVC viewport watchdog");
endmodule
