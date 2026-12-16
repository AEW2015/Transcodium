`timescale 1ns/1ps
module av2_range_tb #(parameter bit FAST = 0);
    logic clk = 0, rst = 1, abort = 0;
    logic in_valid = 0, in_last = 0, in_literal = 0;
    logic [3:0] in_symbol;
    logic [4:0] in_nsyms;
    logic [14:0] in_cdf_prev, in_cdf_cur;
    wire in_ready, out_valid, out_first, out_last, error;
    wire [7:0] out_data;
    wire [18:0] length;
    logic out_ready = 0;
    av2_range #(.RUN_BITS(6), .FAST(FAST)) dut (.*);
    always #2.666 clk = ~clk;

    integer vectors, trace_fd, status;
    integer cycles = 0, partitions = 0, transfers = 0, stalls = 0;
    integer start_cycle, first_cycle, tokens, carries = 0;
    logic random_stalls = 0, measuring = 0, stalled = 0, expect_first = 1;
    logic [9:0] snapshot;
    logic [31:0] seed = 32'hc35574a3;
    always @(negedge clk) begin
        seed <= {seed[30:0], seed[31] ^ seed[21] ^ seed[1] ^ seed[0]};
        if (measuring) out_ready <= !random_stalls || seed[12] || seed[2];
    end

    always @(posedge clk) begin
        cycles = cycles + 1;
        if (cycles > 5000000) $fatal(1, "timeout");
        if (measuring) begin
            if (error !== 0) $fatal(1, "unexpected error in partition %0d", partitions);
            if (stalled && (!out_valid || {out_first, out_last, out_data} !== snapshot))
                $fatal(1, "output changed under stall");
            stalled = out_valid && !out_ready;
            snapshot = {out_first, out_last, out_data};
            if (stalled) stalls = stalls + 1;
            if (in_valid && in_ready) begin
                if (!tokens) start_cycle = cycles;
                tokens = tokens + 1;
            end
            if (out_valid && out_ready) begin
                if (out_first !== expect_first) $fatal(1, "bad first");
                if (out_first) first_cycle = cycles;
                if (dut.digit[8] && !out_last) carries = carries + 1;
                transfers = transfers + 1;
                $fwrite(trace_fd, "%02x", out_data);
                expect_first = out_last;
                if (out_last) begin
                    $fwrite(trace_fd, " %0d %0d %0d\n", tokens,
                            first_cycle - start_cycle, cycles - start_cycle + 1);
                    tokens = 0;
                    partitions = partitions + 1;
                end
            end
        end
    end

    task automatic clear(input logic do_reset);
        begin
            rst = do_reset;
            abort = !do_reset;
            in_valid = 0;
            @(posedge clk);
            if (out_valid || in_ready) $fatal(1, "handshake while clearing");
            @(negedge clk);
            rst = 0;
            abort = 0;
        end
    endtask

    task automatic send;
        begin
            in_valid = 1;
            @(posedge clk);
            while (!in_ready && !error) @(posedge clk);
            @(negedge clk);
            in_valid = 0;
        end
    endtask

    initial begin
        repeat (3) @(negedge clk);
        rst = 0;
        in_literal = 0;
        in_nsyms = 1;
        in_symbol = 0;
        in_cdf_cur = 10;
        send();
        if (!error) $fatal(1, "invalid alphabet accepted");
        clear(0);
        in_nsyms = 2;
        in_symbol = 2;
        send();
        if (!error) $fatal(1, "invalid symbol accepted");
        clear(1);
        in_nsyms = 3;
        in_symbol = 1;
        in_cdf_prev = 11;
        send();
        if (!error) $fatal(1, "descending CDF accepted");
        clear(0);
        in_literal = 1;
        repeat (600) if (!error) send();
        if (!error) $fatal(1, "ff run overflow undetected");
        clear(0);

        // Interrupt once during arithmetic and twice with a held output.
        send();
        clear(0);
        in_last = 1;
        send();
        while (!out_valid) @(negedge clk);
        clear(1);
        send();
        while (!out_valid) @(negedge clk);
        clear(0);

        vectors = $fopen("tokens.txt", "r");
        trace_fd = $fopen("rtl.txt", "w");
        if (!vectors || !trace_fd) $fatal(1, "test files unavailable");
        measuring = 1;
        tokens = 0;
        random_stalls = $test$plusargs("stalls");
        while (!$feof(vectors)) begin
            status = $fscanf(vectors, "%d %d %d %d %d %d\n", in_last, in_literal,
                             in_symbol, in_nsyms, in_cdf_prev, in_cdf_cur);
            if (status == 6) begin
                if (random_stalls && seed[7:6] == 0) repeat (7) @(negedge clk);
                send();
            end else if (status != -1) $fatal(1, "bad vector");
        end
        while (!in_ready) @(negedge clk);
        if (!expect_first || tokens || !carries || (random_stalls && !stalls))
            $fatal(1, "missing test coverage");
        $fclose(vectors);
        $fclose(trace_fd);
        $display("AV2_RANGE_RTL_PASS partitions=%0d bytes=%0d stalled_cycles=%0d",
                 partitions, transfers, stalls);
        $finish;
    end
endmodule
