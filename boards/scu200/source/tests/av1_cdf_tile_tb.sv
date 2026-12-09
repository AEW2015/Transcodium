`timescale 1ns/1ps
module av1_cdf_tile_tb #(
    parameter int ITEMS = 4096,
    parameter int BYTE_AW = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter int MIN_BYTES = 1
);
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;

    logic in_valid = 0, in_ready, adapt;
    logic start = 0;
    logic load_valid = 0, load_ready;
    logic [3:0] load_address, in_address;
    logic [255:0] load_cdf;
    logic [3:0] in_symbol, in_max_symbol;
    logic finish = 0, finish_ready, done, error;
    logic [BYTE_AW-1:0] read_address = 0;
    logic [7:0] read_data;
    logic [BYTE_AW:0] size;
    int feed = 0, retired = 0, cycle = 0;

    logic [255:0] expected_cdf [ITEMS];
    logic [5:0] expected_count [ITEMS];
    logic [15:0] expected_fl [ITEMS], expected_fh [ITEMS];
    logic [3:0] expected_symbol [ITEMS], expected_maximum [ITEMS];

    assign in_address = in_max_symbol - 1'b1;
    av1_adaptive_tile #(.BYTE_ADDRESS_WIDTH(BYTE_AW), .PACKED_ULTRARAM(PACKED_ULTRARAM)) dut (.*);

    always @(posedge clk) begin
        if (!reset) begin
            cycle <= cycle + 1;
            if (error) $fatal(1, "range writer rejected symbol");
            if (dut.cdf_valid && dut.writer_ready) begin
                if (retired >= feed ||
                    {dut.contexts.updated,dut.fl,dut.fh,dut.symbol,dut.max_symbol} !==
                    {expected_count[retired],expected_cdf[retired],expected_fl[retired],
                     expected_fh[retired],expected_symbol[retired],expected_maximum[retired]})
                    $fatal(1, "AV1 CDF or range bounds differ at symbol %0d", retired);
                retired <= retired + 1;
            end
        end
    end

    initial begin
        int fd, result;
        logic [7:0] expected_byte;
        logic [255:0] in_cdf;
        logic [5:0] in_count;
        fd = $fopen("cdf-vectors.txt", "r");
        if (!fd) $fatal(1, "missing oracle vectors");
        repeat (3) @(negedge clk);
        reset = 0;
        for (int n = 2; n <= 16; ++n) begin
            load_address = 4'(n - 2);
            load_cdf = 0;
            for (int i = 0; i < n; ++i)
                load_cdf[16*i+:16] = 16'(32768 * (n - i - 1) / n);
            load_valid = 1;
            do @(posedge clk); while (!load_ready);
            @(negedge clk);
        end
        load_valid = 0;
        start = 1;
        @(negedge clk);
        start = 0;
        for (int i = 0; i < ITEMS; ++i) begin
            in_valid = 0;
            if (i % 7 == 1) @(negedge clk);
            result = $fscanf(fd, "%d %d %d %d %h %d %h %h %h",
                in_max_symbol, in_symbol, adapt, in_count, in_cdf,
                expected_count[i], expected_fl[i], expected_fh[i], expected_cdf[i]);
            if (result != 9) $fatal(1, "truncated oracle vectors");
            expected_symbol[i] = in_symbol;
            expected_maximum[i] = in_max_symbol;
            in_valid = 1;
            do @(posedge clk); while (!in_ready);
            @(negedge clk);
            feed = feed + 1;
        end
        $fclose(fd);
        in_valid = 0;
        while (retired != ITEMS || !finish_ready) @(negedge clk);
        finish = 1;
        @(negedge clk);
        finish = 0;
        wait (done);
        @(negedge clk);
        if (int'(size) < MIN_BYTES) $fatal(1, "tile shorter than the required test scope");
        fd = $fopen("cdf-tile.hex", "r");
        if (!fd) $fatal(1, "missing oracle tile");
        for (int i = 0; i < int'(size); ++i) begin
            read_address = BYTE_AW'(i);
            @(negedge clk);
            if ($fscanf(fd, "%h", expected_byte) != 1 || read_data !== expected_byte)
                $fatal(1, "AV1 tile byte %0d differs", i);
        end
        if ($fscanf(fd, "%h", expected_byte) == 1) $fatal(1, "AV1 output truncated");
        $fclose(fd);
        $display("AV1_CDF_TILE_PASS symbols=%0d bytes=%0d cycles=%0d", retired, size, cycle);
        $finish;
    end

    initial begin
        #(ITEMS * 80 + 100000);
        $fatal(1, "CDF timeout");
    end
endmodule
