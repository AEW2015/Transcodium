`timescale 1ns/1ps
module av1_frame_packet_tb;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;

    logic submit_valid = 0, submit_ready, reject;
    logic [7:0] header_bytes, header_data;
    logic [2:0] tile_size_bytes;
    logic [1:0][17:0] tile_bytes;
    logic header_valid = 0, header_ready;
    logic [16:0] tile_address;
    logic [1:0][7:0] tile_data;
    logic byte_valid, byte_last, byte_ready;
    logic [7:0] byte_data;
    logic [7:0] left [0:131071], right [0:131071], expected [0:196607];
    int expected_size, seen = 0, cycle = 0;
    int configuration, headers, left_file, right_file, gold, output_file;
    int header_count, first_size, second_size, size_width;
    int frame_count = 0;

    av1_frame_packet dut (.*);
    assign byte_ready = cycle % 11 < 7;

    always @(posedge clk) begin
        tile_data[0] <= left[tile_address];
        tile_data[1] <= right[tile_address];
        cycle <= cycle + 1;
        if (byte_valid && byte_ready) begin
            if (seen >= expected_size || byte_data !== expected[seen] ||
                byte_last !== (seen == expected_size-1))
                $fatal(1, "AV1 packet %0d differs at byte %0d", frame_count, seen);
            $fwrite(output_file, "%c", byte_data);
            seen <= seen + 1;
        end
    end

    task automatic offer(input int header_size, width, tile0_size, tile1_size);
        while (!submit_ready) @(negedge clk);
        header_bytes = 8'(header_size);
        tile_size_bytes = 3'(width);
        tile_bytes[0] = 18'(tile0_size);
        tile_bytes[1] = 18'(tile1_size);
        submit_valid = 1;
        @(negedge clk);
        submit_valid = 0;
    endtask

    task automatic reject_case(input int header_size, width, tile0_size, tile1_size);
        offer(header_size, width, tile0_size, tile1_size);
        if (!reject || !submit_ready || byte_valid) $fatal(1, "invalid packet was accepted");
    endtask

    initial begin
        configuration = $fopen("av1-packets.cfg", "r");
        headers = $fopen("av1-packet-headers.hex", "r");
        left_file = $fopen("av1-packet-left.hex", "r");
        right_file = $fopen("av1-packet-right.hex", "r");
        gold = $fopen("av1-packet-expected.hex", "r");
        output_file = $fopen("av1-reframed.obu", "wb");
        if (!configuration || !headers || !left_file || !right_file || !gold || !output_file)
            $fatal(1, "missing frame replay files");
        repeat (3) @(negedge clk);
        reset = 0;
        reject_case(0, 1, 1, 1);
        reject_case(5, 1, 257, 1);
        reject_case(5, 2, 131073, 1);
        reject_case(5, 3, 131072, 65536);
        while ($fscanf(configuration, "%d %d %d %d %d",
                       header_count, size_width, first_size, second_size, expected_size) == 5) begin
            seen = 0;
            for (int i = 0; i < first_size; ++i)
                if ($fscanf(left_file, "%h", left[i]) != 1) $fatal(1, "truncated left tile");
            for (int i = 0; i < second_size; ++i)
                if ($fscanf(right_file, "%h", right[i]) != 1) $fatal(1, "truncated right tile");
            for (int i = 0; i < expected_size; ++i)
                if ($fscanf(gold, "%h", expected[i]) != 1) $fatal(1, "truncated packet oracle");
            offer(header_count, size_width, first_size, second_size);
            if (reject) $fatal(1, "valid frame rejected");
            for (int i = 0; i < header_count; ++i) begin
                header_valid = 0;
                if (i % 3 == 1) @(negedge clk);
                if ($fscanf(headers, "%h", header_data) != 1) $fatal(1, "truncated frame header");
                header_valid = 1;
                do @(posedge clk); while (!header_ready);
                @(negedge clk);
            end
            header_valid = 0;
            while (seen != expected_size) @(negedge clk);
            if (!submit_ready) $fatal(1, "frame writer did not retire");
            frame_count += 1;
        end
        if (!frame_count) $fatal(1, "no replayed packets");
        $fclose(output_file);
        $display("AV1_FRAME_PACKET_PASS frames=%0d", frame_count);
        $finish;
    end

    initial begin
        #20000000;
        $fatal(1, "frame packet watchdog");
    end
endmodule
