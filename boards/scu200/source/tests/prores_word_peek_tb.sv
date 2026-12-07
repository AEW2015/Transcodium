`timescale 1ns/1ps

module prores_word_peek_tb;
    logic [31:0] lookahead, random_state;
    logic [5:0] valid_bits, word_bits;
    logic [7:0] codebook;
    logic word_valid, invalid_word;
    logic [30:0] word_code;
    logic [3:0] small_code;
    prores_word_peek dut (.*);

    task automatic check;
        #1;
        if (small_code != (!word_valid ? 4'd0 : word_code < 15 ? 4'(word_code) : 4'd15))
            $fatal(1, "Saturation differs from decoded VLC book=%h lookahead=%h bits=%0d",
                   codebook, lookahead, valid_bits);
    endtask

    initial begin
        valid_bits = 32;
        for (int book = 0; book < 256; book++) begin
            codebook = 8'(book);
            for (int prefix = 0; prefix < 32; prefix++) begin
                for (int suffix = 0; suffix < 1024; suffix++) begin
                    lookahead = (32'h80000000 >> prefix) | ((32'(suffix) << 21) >> prefix >> 1);
                    check();
                end
            end
        end
        random_state = 32'h88401232;
        for (int i = 0; i < 100000; i++) begin
            random_state = (random_state >> 1) ^ (32'h802da6a5 & {32{random_state[0]}});
            lookahead = random_state;
            valid_bits = 6'(i % 33);
            codebook = 8'(i);
            check();
        end
        $display("VLC_SMALL_CODE_PASS cases=%0d", 256*32*1024+100000);
        $finish;
    end
endmodule
