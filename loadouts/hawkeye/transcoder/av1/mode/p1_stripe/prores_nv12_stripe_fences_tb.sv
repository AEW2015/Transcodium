`timescale 1ns/1ps
module prores_nv12_stripe_fences_tb;
    logic clk = 0, rst = 1, launch = 0;
    logic issue = 0, response = 0, response_error = 0, abort_frame = 0;
    logic [16:0] issue_line = 0, ready;
    logic fault;
    logic [16:0] expected = 0;
    int submitted, received;

    always #5 clk = !clk;
    prores_nv12_stripe_fences dut (.*);

    task automatic tick(input bit send_line, input int line_number, input bit accept_b, input bit bad_b = 0);
        @(negedge clk);
        issue = send_line;
        issue_line = 17'(line_number);
        response = accept_b;
        response_error = bad_b;
        @(posedge clk);
        #1;
        issue = 0;
        response = 0;
        #1;
    endtask

    task automatic start_frame;
        @(negedge clk);
        rst = 0;
        issue = 0;
        response = 0;
        abort_frame = 0;
        launch = 1;
        @(negedge clk);
        launch = 0;
        expected = '0;
        if (fault || ready != expected) $fatal(1, "new surface retained a stale fence");
    endtask

    task automatic write_stripe(input int stripe);
        int luma, count, lines_sent, lines_retired, address;
        bit request, complete;
        luma = (stripe == 16 ? 56 : 64) * 60;
        count = luma + luma / 2;
        lines_sent = 0;
        lines_retired = 0;
        for (int cycle = 0; lines_retired < count; cycle++) begin
            request = lines_sent < count && (lines_sent - lines_retired < 8 || cycle % 9 != 8);
            complete = lines_sent > lines_retired && cycle % 9 != 8 && cycle >= 8;
            address = lines_sent < luma ? stripe * 3840 + lines_sent :
                      64800 + stripe * 1920 + lines_sent - luma;
            tick(request, address, complete);
            if (request) lines_sent++;
            if (complete) lines_retired++;
            if (lines_retired == count) expected[stripe] = 1;
            if (ready != expected || fault)
                $fatal(1, "stripe %0d exposed before complete Y/UV write retirement", stripe);
        end
        submitted += lines_sent;
        received += lines_retired;
    endtask

    initial begin
        repeat (2) @(posedge clk);
        start_frame();
        for (int stripe = 0; stripe < 17; stripe += 2) write_stripe(stripe);
        for (int stripe = 1; stripe < 17; stripe += 2) write_stripe(stripe);
        if (ready != '1 || fault || submitted != 97200 || received != 97200)
            $fatal(1, "complete surface did not publish all 17 fences");

        @(negedge clk);
        abort_frame = 1;
        issue = 0;
        response = 0;
        #1;
        if (!fault || ready != '0) $fatal(1, "abort exposed an old stripe");

        start_frame();
        tick(1, 0, 0);
        tick(0, 0, 1, 1);
        tick(0, 0, 0);
        if (!fault || ready != '0) $fatal(1, "failed B response was counted");

        start_frame();
        tick(0, 0, 1);
        tick(0, 0, 0);
        if (!fault || ready != '0) $fatal(1, "unsolicited B response accepted");

        start_frame();
        tick(1, 97200, 0);
        tick(0, 0, 0);
        if (!fault || ready != '0) $fatal(1, "out-of-surface line accepted");

        start_frame();
        write_stripe(0);
        if (ready != 17'd1 || fault) $fatal(1, "valid surface failed after clearing faults");
        $display("PRORES_STRIPE_FENCES_PASS complete_lines=97200 stripes=17 restart_lines=5760");
        $finish;
    end
endmodule
