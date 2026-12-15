`timescale 1ns/1ps
module writer_tb;
    logic clk = 0, reset = 1, start = 0, submit = 0, finish = 0;
    always #2 clk = !clk;
    logic [3:0] symbol = 0;
    wire [15:0] fl = 16'd32768 - 16'(symbol)*16'd2048;
    wire [15:0] fh = fl - 16'd2048;
    wire ready, done, error, byte_valid, byte_last;
    wire [7:0] byte_data;
    int ticks = 0, count, golden, expected, stalls = 0;
    int longest_carry = 0, longest_ff = 0;
    bit stalled, early, last_seen, aborting;
    logic [8:0] saved;
    wire byte_ready = !aborting && ticks%13 < 7 && (!byte_last || ticks%3 == 0);
    tile_bytes #(.NO_FLUSH_FAST_PATH(1), .RETIRE_NO_FLUSH_AT_COMMIT(1)) dut (
        .clk, .reset, .start, .submit, .finish, .symbol, .max_symbol(4'd15), .fl, .fh,
        .ready, .done, .error, .byte_valid, .byte_data, .byte_last, .byte_ready
    );

    always @(posedge clk) begin
        ticks++;
        if (ticks > 1000000) $fatal(1, "Watchdog");
        if (reset || start) begin
            count = 0;
            stalled = 0;
            early = 0;
            last_seen = 0;
        end else begin
            if (error) $fatal(1, "Unexpected error");
            if (stalled && (!byte_valid || {byte_last, byte_data} !== saved))
                $fatal(1, "Unstable output while stalled");
            stalled = byte_valid && !byte_ready;
            saved = {byte_last, byte_data};
            if (stalled) stalls++;
            if (done != last_seen) $fatal(1, "done out of order");
            if (byte_valid && byte_ready) begin
                if (last_seen) $fatal(1, "Byte after last");
                if (dut.carry && dut.ff_count > longest_carry) longest_carry = dut.ff_count;
                if (!dut.carry && dut.ff_count > longest_ff) longest_ff = dut.ff_count;
                if (!dut.finishing) early = 1;
                expected = $fgetc(golden);
                if (expected < 0 || byte_data !== expected[7:0])
                    $fatal(1, "Wrong byte %0d, got %02x expected %02x",count,byte_data,expected);
                last_seen = byte_last;
                count++;
            end
        end
    end

    task automatic encode(input string name);
        int fd, value;
        fd = $fopen({name,".symbols"},"rb");
        golden = $fopen({name,".tile"},"rb");
        if (!fd || !golden) $fatal(1, "Missing fixture");
        start = 1;
        @(negedge clk);
        start = 0;
        if (error || done || byte_valid) $fatal(1, "Restart failed");
        value = $fgetc(fd);
        while (value >= 0) begin
            symbol = value[3:0];
            submit = 1;
            do @(posedge clk); while (!ready);
            @(negedge clk);
            submit = 0;
            value = $fgetc(fd);
        end
        $fclose(fd);
        finish = 1;
        do @(posedge clk); while (!ready);
        @(negedge clk);
        finish = 0;
        while (!done) @(negedge clk);
        if ($fgetc(golden) >= 0 || !last_seen) $fatal(1, "Truncated tile");
        if (name == "random" && !early) $fatal(1, "No output before finish");
        $fclose(golden);
        $display("SU65_STREAM_WRITER_TILE %s bytes=%0d",name,count);
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        aborting = 1;
        submit = 1;
        while (!byte_valid) @(negedge clk);
        repeat (5) @(negedge clk);
        reset = 1;
        submit = 0;
        @(negedge clk);
        reset = 0;
        aborting = 0;
        @(negedge clk);
        if (!ready || byte_valid || done || error) $fatal(1, "Reset failed");
        encode("empty");
        encode("below");
        encode("above");
        encode("leading");
        encode("random");
        if (longest_carry < 500 || longest_ff < 500 || stalls < 1000)
            $fatal(1, "Insufficient carry, FF or stall coverage");
        $display("SU65_STREAM_WRITER_PASS carry_run=%0d ff_run=%0d stalls=%0d",
            longest_carry,longest_ff,stalls);
        $finish;
    end
endmodule
