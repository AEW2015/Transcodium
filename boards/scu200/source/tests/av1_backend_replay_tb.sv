`timescale 1ns/1ps
module av1_backend_replay_tb;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic in_valid = 0, in_last, in_ready;
    logic [287:0] in_data;
    logic byte_valid, byte_ready, byte_last, keyframe, stream_error;
    logic [7:0] byte_data;
    logic [255:0] input_words [0:131071];
    logic [7:0] expected [0:196607];
    logic expected_key;
    int size, seen = 0, cycles = 0, began, count;

    assign byte_ready = cycles % 13 < 9;
    av1_backend_replay dut (.*);

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!reset && byte_valid && byte_ready) begin
            if (seen >= size || byte_data !== expected[seen] ||
                byte_last !== (seen == size-1) || keyframe !== expected_key)
                $fatal(1, "AV1 replay differs at byte %0d", seen);
            seen <= seen + 1;
        end
    end

    initial begin
        int configuration;
        configuration = $fopen("replay.cfg", "r");
        if (!configuration) $fatal(1, "missing AV1 replay fixtures");
        repeat (3) @(negedge clk);
        reset = 0;
        in_data = '1;
        in_last = 0;
        in_valid = 1;
        @(negedge clk);
        in_valid = 0;
        if (!stream_error || byte_valid) $fatal(1, "bad replay descriptor was accepted");
        reset = 1;
        repeat (3) @(negedge clk);
        reset = 0;
        for (int frame = 0; frame < 2; ++frame) begin
            seen = 0;
            if ($fscanf(configuration, "%d %d %d", count, size, expected_key) != 3)
                $fatal(1, "missing AV1 replay metadata");
            $readmemh($sformatf("input-%0d.hex", frame), input_words, 0, count-1);
            $readmemh($sformatf("expected-%0d.hex", frame), expected, 0, size-1);
            began = cycles;
            for (int beat = 0; beat < count; ++beat) begin
                in_data = {32'hffffffff, input_words[beat]};
                in_last = beat == count-1;
                in_valid = 1;
                do begin
                    @(posedge clk);
                    if (beat == 0 && !dut.descriptor_ok)
                        $fatal(1, "fixture descriptor is invalid value=%h records=%0d last=%b",
                               in_data, dut.input_records, in_last);
                    if (stream_error)
                        $fatal(1, "valid replay input rejected frame=%0d beat=%0d descriptor=%h",
                               frame, beat, input_words[0]);
                end while (!in_ready);
                @(negedge clk);
                in_valid = 0;
            end
            while (seen < size) begin
                @(negedge clk);
                if (stream_error) $fatal(1, "valid replay output rejected");
            end
            $display("AV1_REPLAY_FRAME frame=%0d bytes=%0d cycles=%0d", frame, seen, cycles-began);
        end
        $display("AV1_REPLAY_PASS");
        $finish;
    end
    initial #100000000 $fatal(1, "AV1 backend replay watchdog");
endmodule
