`timescale 1ns/1ps
module av1_two_tile_backend_tb #(
    parameter int CONTEXT_ADDRESS_WIDTH = 4,
    parameter int TILE_ADDRESS_WIDTH = 13,
    parameter bit PACKED_ULTRARAM = 0
);
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;

    logic [1:0] load_valid = 0, load_ready, in_valid = 0, in_ready, adapt;
    logic [1:0] finish = 0, finish_ready;
    logic [1:0][CONTEXT_ADDRESS_WIDTH-1:0] load_address, in_address;
    logic [1:0][3:0] in_symbol, in_max_symbol;
    logic [1:0][255:0] load_cdf;
    logic start_valid = 0, start_ready;
    logic [7:0] header_bytes = 1, header_data = 8'h10;
    logic [2:0] tile_size_bytes = 2;
    logic header_valid = 0, header_ready;
    logic byte_valid, byte_last, byte_ready, frame_error;
    logic [7:0] byte_data;
    logic [1:0] loaded = 0;
    logic [7:0] expected [0:16383];
    int cycles = 0, seen = 0, output_size;

    av1_two_tile_backend #(
        .CONTEXT_ADDRESS_WIDTH(CONTEXT_ADDRESS_WIDTH),
        .TILE_ADDRESS_WIDTH(TILE_ADDRESS_WIDTH), .PACKED_ULTRARAM(PACKED_ULTRARAM)
    ) dut (.*);
    assign byte_ready = cycles % 13 < 8;

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (!reset && frame_error) $fatal(1, "combined AV1 backend rejected frame");
        if (byte_valid && byte_ready) begin
            if (seen >= output_size || byte_data !== expected[seen] ||
                byte_last !== (seen == output_size-1))
                $fatal(1, "combined AV1 backend differs at byte %0d", seen);
            seen <= seen + 1;
        end
    end

    for (genvar lane = 0; lane < 2; ++lane) begin : inputs
        initial begin
            int source, ignored_count, low, high, next_count, count = 0;
            logic [255:0] previous, updated;
            wait (!reset);
            @(negedge clk);
            for (int n = 2; n <= 16; ++n) begin
                load_cdf[lane] = 0;
                for (int i = 0; i < n; ++i)
                    load_cdf[lane][16*i+:16] = 16'(32768 * (n - i - 1) / n);
                load_address[lane] = CONTEXT_ADDRESS_WIDTH'(n-2);
                load_valid[lane] = 1;
                do @(posedge clk); while (!load_ready[lane]);
                @(negedge clk);
            end
            load_valid[lane] = 0;
            loaded[lane] = 1;
            @(negedge start_valid);
            repeat (lane * 29) @(negedge clk);
            source = $fopen("cdf-vectors.txt", "r");
            if (!source) $fatal(1, "missing AV1 tile vectors");
            while ($fscanf(source, "%d %d %d %d %h %d %h %h %h",
                           in_max_symbol[lane], in_symbol[lane], adapt[lane], ignored_count,
                           previous, next_count, low, high, updated) == 9) begin
                in_address[lane] = CONTEXT_ADDRESS_WIDTH'(in_max_symbol[lane]) - 1'b1;
                in_valid[lane] = 1;
                do @(posedge clk); while (!in_ready[lane]);
                @(negedge clk);
                in_valid[lane] = 0;
                count += 1;
            end
            if (count != 4096) $fatal(1, "unexpected symbol count");
            $fclose(source);
            finish[lane] = 1;
            do @(posedge clk); while (!finish_ready[lane]);
            @(negedge clk);
            finish[lane] = 0;
        end
    end

    initial begin
        int config_file, packet_file, unused;
        config_file = $fopen("av1-packets.cfg", "r");
        packet_file = $fopen("av1-packet-expected.hex", "r");
        if (!config_file || !packet_file ||
            $fscanf(config_file, "%d %d %d %d %d",
                    unused, unused, unused, unused, output_size) != 5)
            $fatal(1, "missing combined AV1 packet fixture");
        for (int i = 0; i < output_size; ++i)
            if ($fscanf(packet_file, "%h", expected[i]) != 1) $fatal(1, "oracle packet truncated");
        $fclose(config_file);
        $fclose(packet_file);
        repeat (3) @(negedge clk);
        reset = 0;
        wait (&loaded);
        @(negedge clk);
        start_valid = 1;
        do @(posedge clk); while (!start_ready);
        @(negedge clk);
        start_valid = 0;
        header_valid = 1;
        do @(posedge clk); while (!header_ready);
        @(negedge clk);
        header_valid = 0;
        while (seen != output_size) @(negedge clk);
        if (!start_ready) $fatal(1, "dual tile backend did not retire the packet");
        $display("AV1_TWO_TILE_BACKEND_PASS bytes=%0d", seen);
        $finish;
    end
    initial #2000000 $fatal(1, "combined AV1 backend watchdog");
endmodule
