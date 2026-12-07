`timescale 1ns/1ps

module packet_dma_read_window_tb #(
    parameter int REQUESTS = 8
);
    logic clk = 0;
    always #2 clk = !clk;
    logic reset, start, done, error;
    logic [63:0] start_address, issue_address;
    logic [31:0] start_bytes;
    logic issue_valid, issue_ready;
    logic [7:0] issue_length, issue_tag;
    logic rc_valid, rc_pending, rc_terminal;
    logic [255:0] rc_data, out_data;
    logic [42:0] rc_user;
    logic [31:0] out_keep;
    logic out_valid, out_last, out_ready;

    packet_dma_read_window #(.REQUESTS(REQUESTS)) dut (.*);

    int cycle, issued, received, terminals;
    logic [63:0] expected_address;
    logic [63:0] request_address [32];
    logic [7:0] request_tag [32];
    int request_size [32];
    logic check_output;
    assign issue_ready = cycle % 5 != 0;
    assign out_ready = cycle % 7 >= 3;

    function automatic logic [7:0] sample_byte(input logic [63:0] address);
        return address[7:0] ^ address[15:8] ^ {address[4:0], address[7:5]};
    endfunction

    function automatic logic [31:0] sample_word(input logic [63:0] address);
        for (int i = 0; i < 4; ++i)
            sample_word[8*i+:8] = sample_byte(address + 64'(i));
    endfunction

    always @(posedge clk) begin
        if (reset) cycle <= 0;
        else cycle <= cycle + 1;
        if (start) begin
            issued <= 0;
            received <= 0;
            terminals <= 0;
            expected_address <= start_address;
        end else if (!reset) begin
            if (issue_valid && issue_ready) begin
                if (issue_length == 0 || issue_length > 128 || issue_length % 32 != 0 ||
                    issue_address != expected_address || issue_address[6:0] + int'(issue_length) > 128 ||
                    int'(issue_tag) >= REQUESTS)
                    $fatal(1, "Malformed read request %0d", issued);
                request_address[issued] <= issue_address;
                request_tag[issued] <= issue_tag;
                request_size[issued] <= int'(issue_length);
                expected_address <= issue_address + 64'(issue_length);
                issued <= issued + 1;
            end
            if (out_valid && out_ready) begin
                if (!check_output || out_last != (received + 32 >= start_bytes))
                    $fatal(1, "Unexpected output at byte %0d", received);
                for (int i = 0; i < 32; ++i) begin
                    if (out_keep[i] != (received + i < start_bytes) ||
                        (out_keep[i] && out_data[8*i+:8] != sample_byte(start_address + 64'(received+i))))
                        $fatal(1, "Output order, content or keep mismatch at byte %0d", received+i);
                end
                received <= received + $countones(out_keep);
            end
            if (rc_terminal) terminals <= terminals + 1;
        end
    end

    function automatic logic [95:0] header(
        input int request, offset, count, input bit corrupt = 0
    );
        header = 0;
        header[11:0] = 12'(request_address[request] + 64'(offset));
        header[28:16] = 13'(request_size[request] - offset + (corrupt ? 4 : 0));
        header[30] = offset + count == request_size[request];
        header[42:32] = 11'(count / 4);
        header[71:64] = request_tag[request];
    endfunction

    task automatic drive(input logic [255:0] payload, input logic [42:0] flags);
        @(negedge clk);
        rc_data = payload;
        rc_user = flags;
        rc_valid = 1;
    endtask

    task automatic idle_rc;
        @(negedge clk);
        rc_valid = 0;
    endtask

    task automatic fragment(input int request, offset, count, skip = 0, input bit corrupt = 0);
        int sent, first_lane, lanes;
        logic [255:0] beat;
        logic [42:0] flags;
        sent = skip;
        while (sent < count / 4) begin
            beat = 0;
            flags = 0;
            first_lane = sent == 0 ? 3 : 0;
            lanes = count / 4 - sent;
            if (lanes > 8 - first_lane) lanes = 8 - first_lane;
            if (sent == 0) begin
                flags[32] = 1;
                beat[95:0] = header(request, offset, count, corrupt);
            end
            for (int lane = first_lane; lane < first_lane + lanes; ++lane) begin
                beat[32*lane+:32] = sample_word(request_address[request] + 64'(offset + 4*sent));
                flags[4*lane+:4] = '1;
                ++sent;
            end
            if (sent == count / 4) begin
                flags[34] = 1;
                flags[37:35] = 3'(first_lane + lanes - 1);
            end
            drive(beat, flags);
        end
    endtask

    task automatic straddle(input int first, second);
        // Both requests have a 64-byte first fragment. Pack the three
        // trailing words of one tag with the next tag's header and one word.
        logic [255:0] beat;
        logic [42:0] flags;
        beat = 0;
        beat[95:0] = header(first, 0, 64);
        for (int i = 0; i < 5; ++i)
            beat[96+i*32+:32] = sample_word(request_address[first] + 64'(4*i));
        drive(beat, 43'h001_ffff_f000);
        for (int i = 0; i < 8; ++i)
            beat[i*32+:32] = sample_word(request_address[first] + 64'(20+4*i));
        drive(beat, 43'h000_ffff_ffff);
        beat = 0;
        for (int i = 0; i < 3; ++i)
            beat[i*32+:32] = sample_word(request_address[first] + 64'(52+4*i));
        beat[223:128] = header(second, 0, 64);
        beat[255:224] = sample_word(request_address[second]);
        flags = 0;
        flags[31:0] = 32'hf000_0fff;
        flags[32] = 1;
        flags[34] = 1;
        flags[37:35] = 2;
        drive(beat, flags);
        fragment(second, 0, 64, 1);
        if (request_size[first] == 128) fragment(first, 64, 64);
        if (request_size[second] == 128) fragment(second, 64, 64);
    endtask

    task automatic command(input logic [63:0] address, input int size, input bit good);
        @(negedge clk);
        start = 1;
        start_address = address;
        start_bytes = size;
        check_output = good;
        @(negedge clk);
        start = 0;
    endtask

    initial begin
        reset = 1;
        start = 0;
        rc_valid = 0;
        repeat (4) @(negedge clk);
        reset = 0;

        command(64'h12_f00fc0, 64 + 128*(2*REQUESTS-2) + 97, 1);
        for (int wave = 0; wave < 2; ++wave) begin
            int first, last;
            first = wave * REQUESTS;
            last = first + REQUESTS - 1;
            wait (issued == last + 1);
            straddle(last, last - 1);
            for (int index = last - 2; index >= first; --index) begin
                fragment(index, 0, 64);
                if (request_size[index] == 128) fragment(index, 64, 64);
            end
            idle_rc();
        end
        wait (done);
        if (error || issued != 2*REQUESTS || received != start_bytes ||
            terminals != issued || rc_pending)
            $fatal(1, "Reverse-order or split completion check failed");

        command(64'h12_f02100, 256, 0);
        wait (issued == 2);
        fragment(1, 0, 128);
        fragment(0, 0, 128, 0, 1);
        idle_rc();
        wait (done);
        if (!error || received != 0 || terminals != 2 || rc_pending)
            $fatal(1, "Corrupt leading completion did not drain the younger tag");

        command(64'h12_f033e0, 17, 1);
        wait (issued == 1);
        if (request_size[0] != 32) $fatal(1, "Bad final request size");
        fragment(0, 0, 32);
        idle_rc();
        wait (done);
        if (error || received != 17 || terminals != 1)
            $fatal(1, "Clean command after error did not recover");
        $display("PACKET_READ_WINDOW_PASS credits=%0d", REQUESTS);
        $finish;
    end

    initial #100_000 $fatal(1, "Window timed out: start=%h issued=%0d received=%0d terminals=%0d pending=%0d head=%0d tail=%0d fault=%0d active tags=%b",
                           start_address, issued, received, terminals, dut.pending,
                           dut.head, dut.tail, dut.faulted, dut.awaiting_completion);
endmodule
