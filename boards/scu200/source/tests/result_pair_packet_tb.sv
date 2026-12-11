`timescale 1ns/1ps

module result_pair_packet_tb;
    logic clk = 0;
    always #5 clk = ~clk;

    logic reset = 1;
    logic pair_valid = 0, pair_ready, pair_last = 0;
    logic [16:0] pair_data = 0;
    logic word_valid, word_ready = 0, word_last;
    logic [255:0] word_data;
    logic [31:0] word_keep;
    int cycles, received, packets;
    int packet_lengths [5] = '{31, 32, 33, 64, 65};
    logic held;
    logic [288:0] pending;

    result_pair_packet dut (.*);

    always @(negedge clk)
        word_ready <= !reset && cycles % 7 >= 3;

    always @(posedge clk) begin
        if (reset) begin
            cycles <= 0;
            received <= 0;
            packets <= 0;
            held <= 0;
        end else begin
            cycles <= cycles + 1;
            held <= word_valid && !word_ready;
            pending <= {word_last, word_keep, word_data & keep_mask(word_keep)};
            if (held && (!word_valid || pending !== {word_last, word_keep, word_data & keep_mask(word_keep)}))
                $fatal(1, "Word changed while stalled");
            if (word_valid && word_ready) begin
                if (word_keep != (packet_lengths[packets] - received >= 32 ?
                    32'hffff_ffff : (32'd1 << (packet_lengths[packets] - received)) - 1))
                    $fatal(1, "Wrong valid byte lanes");
                for (int index = 0; index < 32; index++)
                    if (word_keep[index] && word_data[index*8 +: 8] !== sample(received + index))
                        $fatal(1, "Wrong byte at packet %0d offset %0d", packets, received + index);
                if (word_last !== (received + $countones(word_keep) == packet_lengths[packets]))
                    $fatal(1, "Wrong last flag");
                if (word_last) begin
                    received <= 0;
                    packets <= packets + 1;
                end else begin
                    received <= received + $countones(word_keep);
                end
            end
        end
    end

    function automatic logic [255:0] keep_mask(input logic [31:0] keep);
        for (int index = 0; index < 32; index++)
            keep_mask[index*8 +: 8] = {8{keep[index]}};
    endfunction

    function automatic logic [7:0] sample(input int index);
        return 8'(index * 73 + 5);
    endfunction

    task automatic send(input int offset, input int count, input bit last);
        @(negedge clk);
        pair_valid = 1;
        pair_last = last;
        pair_data = {(count == 2), sample(offset + 1), sample(offset)};
        do @(posedge clk); while (!pair_ready);
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        send(100, 2, 0);
        @(negedge clk);
        pair_valid = 0;
        reset = 1;
        repeat (3) @(negedge clk);
        reset = 0;
        foreach (packet_lengths[packet_index]) begin
            // Force the first pair crossing to start at offset 31.
            send(0, 1, 0);
            for (int offset = 1; offset < packet_lengths[packet_index]; offset += 2) begin
                automatic int count = packet_lengths[packet_index] - offset == 1 ? 1 : 2;
                send(offset, count, offset + count == packet_lengths[packet_index]);
            end
        end
        @(negedge clk);
        pair_valid = 0;
        wait (packets == 5);
        $display("RESULT_PAIR_PACKET_PASS packets=%0d", packets);
        $finish;
    end

    initial #10000 $fatal(1, "Result pair packer timed out");
endmodule
