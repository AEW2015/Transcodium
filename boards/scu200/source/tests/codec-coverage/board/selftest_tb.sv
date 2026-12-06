`timescale 1ns/1ps

module selftest_tb;
    logic clk = 0, reset = 1, start = 0;
    logic busy, done, passed;
    logic [31:0] encoded_bytes, encoded_crc;
    int expected_bytes;
    logic [31:0] expected_crc;
    always #5 clk = !clk;

    avc_pcm_selftest dut (.*);

    initial begin
        if (!$value$plusargs("expect_bytes=%d", expected_bytes) ||
            !$value$plusargs("expect_crc=%h", expected_crc))
            $fatal(1, "Provide an independent AVC byte-count and CRC oracle");
        repeat (4) @(negedge clk);
        reset = 0;
        repeat (2) begin
            start = 1;
            @(negedge clk);
            start = 0;
            wait (done);
            @(negedge clk);
            if (busy || !passed || encoded_bytes != 32'(expected_bytes) || encoded_crc != expected_crc)
                $fatal(1, "Self-test failure pass=%b bytes=%0d crc32=%08x", passed, encoded_bytes, encoded_crc);
        end
        $display("SCU200_AVC_SELFTEST_PASS repeats=2 bytes=%0d crc32=%08x", encoded_bytes, encoded_crc);
        $finish;
    end

    initial begin
        #250000000;
        $fatal(1, "AVC self-test timeout");
    end
endmodule
