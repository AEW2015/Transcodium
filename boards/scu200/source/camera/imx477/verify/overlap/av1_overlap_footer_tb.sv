`timescale 1ns/1ps
module av1_overlap_footer_tb;
    logic clk=0, reset=1;
    always #5 clk=~clk;
    logic encoded_valid=0, encoded_last=0, encoded_key=1, encoded_ready;
    logic [7:0] encoded_data=0;
    logic picture_valid=0, picture_ready, picture_good=1;
    logic [63:0] picture_frame_id=64'h1234567812345678, picture_capture_ticks=64'h89abcdef89abcdef;
    logic byte_valid, byte_last, byte_key, byte_ready=0, error;
    logic [7:0] byte_data;
    logic [535:0] got=0;
    integer accepted=0, cycles=0;
    av1_overlap_footer dut (.*);
    logic [511:0] footer;
    always @(negedge clk) if (!reset) byte_ready = cycles%5 != 3;
    always @(posedge clk) if (!reset) begin
        cycles++;
        if (byte_valid && byte_ready) begin
            if (byte_last != (accepted == 66) || !byte_key) $fatal(1, "bad stream framing");
            got[8*accepted+:8] = byte_data;
            accepted++;
        end
    end

    task automatic send(input logic [7:0] data, input logic last);
        @(negedge clk);
        encoded_data=data; encoded_last=last; encoded_valid=1;
        do @(posedge clk); while (!encoded_ready);
        @(negedge clk);
        encoded_valid=0;
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset=0;
        send(8'h11,0); send(8'h22,0); send(8'h33,1);
        picture_valid=1;
        do @(posedge clk); while (!picture_ready);
        @(negedge clk);
        picture_valid=0;
        picture_frame_id=0;
        picture_capture_ticks=0;
        wait(accepted==67);
        @(negedge clk);
        footer=got[24+:512];
        if (got[23:0] != 24'h332211 || footer[63:0] != 64'h1234567812345678 ||
            footer[127:64] != 64'h89abcdef89abcdef || footer[159:128] != 187500000 ||
            footer[287:256] != 32'h35525043 || footer[303:288] != 5 || footer[319:304] != 64 ||
            footer[351:320] != 3 || footer[383:352] != 3133440 ||
            footer[399:384] != 1920 || footer[415:400] != 1080 || footer[431:416] != 1088 || error)
            $fatal(1, "incorrect CPR5 footer");
        $display("AV1_OVERLAP_FOOTER_PASS %0d bytes", accepted);
        $finish;
    end
    initial begin #5000; $fatal(1, "timeout"); end
endmodule
