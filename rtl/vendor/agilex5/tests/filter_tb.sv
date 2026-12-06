module filter_tb #(parameter int BACKEND = 0);
    bit clk;
    always #5 clk = !clk;
    bit reset, in_valid, out_ready;
    logic in_ready, out_valid, issue, loading;
    bit [1:0] phase;
    bit [71:0] pixels;
    logic signed [31:0] sum_a, sum_b;
    if (BACKEND == 2) begin : resident
        hevc_luma_resident dut (.*);
    end else begin : single
        hevc_luma_pair #(.NATIVE(BACKEND == 1)) dut (.*);
    end

    const int weights [4][8] = '{
        '{ 0, 0,   0, 64,  0,   0, 0,  0},
        '{-1, 4, -10, 58, 17,  -5, 1,  0},
        '{-1, 4, -11, 40, 40, -11, 4, -1},
        '{ 0, 1,  -5, 17, 58, -10, 4, -1}
    };
    typedef struct packed {
        logic signed [31:0] a;
        logic signed [31:0] b;
    } pair;
    pair expected[$], value, result;
    int completed, loaded_cycles, cycles;
    int forced_stall = 20;
    bit saturated;
    int consecutive, longest;
    bit taken;

    function automatic pair oracle(input bit [1:0] frac, input bit [71:0] window);
        pair work_pair;
        work_pair = '0;
        for (int i = 0; i < 8; ++i) begin
            work_pair.a += int'(window[i*8 +: 8]) * weights[frac][i];
            work_pair.b += int'(window[(i+1)*8 +: 8]) * weights[frac][i];
        end
        return work_pair;
    endfunction

    always @(posedge clk) begin
        taken = in_valid && in_ready;
        if (reset) begin
            expected.delete();
            consecutive = 0;
        end
        else begin
            cycles++;
            consecutive = taken ? consecutive + 1 : 0;
            if (consecutive > longest) longest = consecutive;
            if (loading) loaded_cycles++;
            if (out_valid && out_ready) begin
                if (expected.size() == 0) $fatal(1, "spurious result");
                value = expected.pop_front();
                if (sum_a !== value.a || sum_b !== value.b)
                    $fatal(1, "result %0d got (%0d,%0d) expected (%0d,%0d)",
                           completed, sum_a, sum_b, value.a, value.b);
                completed++;
            end
            if (taken) begin
                result = oracle(phase, pixels);
                expected.push_back(result);
            end
        end
    end

    task automatic submit(input bit [1:0] frac, input bit [71:0] window);
        phase = frac;
        pixels = window;
        in_valid = 1;
        do begin
            @(negedge clk);
            out_ready = forced_stall == 0 && (saturated || $urandom_range(0, 3) != 0);
            if (forced_stall > 0) forced_stall--;
        end while (!taken);
        in_valid = 0;
    endtask

    task automatic replay_trace(input string filename);
        int handle, rc, frac, sample_value, expected_a, expected_b, count;
        int trace_start, load_start;
        bit [71:0] trace_window;
        pair calculated;
        handle = $fopen(filename, "r");
        if (handle == 0) $fatal(1, "cannot open trace %s", filename);
        trace_start = cycles;
        load_start = loaded_cycles;
        rc = $fscanf(handle, "%d", frac);
        while (rc == 1) begin
            if (frac < 0 || frac > 3) $fatal(1, "bad trace phase at %0d", count);
            for (int i = 0; i < 9; ++i) begin
                if ($fscanf(handle, "%d", sample_value) != 1 ||
                    sample_value < 0 || sample_value > 255)
                    $fatal(1, "bad trace sample at %0d", count);
                trace_window[i*8 +: 8] = 8'(sample_value);
            end
            if ($fscanf(handle, "%d %d", expected_a, expected_b) != 2)
                $fatal(1, "missing trace result at %0d", count);
            calculated = oracle(2'(frac), trace_window);
            if (calculated.a != expected_a || calculated.b != expected_b)
                $fatal(1, "trace oracle disagrees at row %0d", count);
            submit(2'(frac), trace_window);
            count++;
            rc = $fscanf(handle, "%d", frac);
        end
        if (!$feof(handle) || count == 0) $fatal(1, "invalid or empty trace");
        $fclose(handle);
        out_ready = 1;
        repeat (20) @(negedge clk);
        if (expected.size() != 0 || completed != 1133 + count)
            $fatal(1, "missing trace results");
        $display("TRACE_PASS backend=%0d windows=%0d cycles=%0d reload_cycles=%0d",
                 BACKEND, count, cycles - trace_start, loaded_cycles - load_start);
    endtask

    bit [71:0] window;
    string trace_path;
    initial begin
        reset = 1;
        repeat (3) @(negedge clk);
        reset = 0;
        // Fill an inflight request and then abandon it on reset.
        submit(2, '1);
        reset = 1;
        repeat (3) @(negedge clk);
        reset = 0;
        forced_stall = 40;
        submit(2, 72'h000000000040000000);
        for (int frac = 0; frac < 4; ++frac) begin
            submit(2'(frac), '0);
            submit(2'(frac), '1);
            submit(2'(frac), 72'hff00ff00ff00ff00ff);
        end
        for (int n = 0; n < 1024; ++n) begin
            for (int i = 0; i < 9; ++i) window[i*8 +: 8] = 8'($urandom);
            submit(2'(n / 32), window);
        end
        saturated = 1;
        out_ready = 1;
        for (int n = 0; n < 96; ++n) begin
            window[7:0] = 8'(n);
            submit(1, window);
        end
        out_ready = 1;
        repeat (20) @(negedge clk);
        if (expected.size() != 0 || completed != 1133) $fatal(1, "missing results");
        if (longest < 96) $fatal(1, "failed to accept one window per cycle");
        $display("FILTER_PASS backend=%0d windows=%0d cycles=%0d reload_cycles=%0d issue_run=%0d",
                 BACKEND, completed, cycles, loaded_cycles, longest);
        if ($value$plusargs("trace=%s", trace_path)) replay_trace(trace_path);
        $finish;
    end
    initial begin
        #10000000;
        $fatal(1, "test timeout");
    end
endmodule
