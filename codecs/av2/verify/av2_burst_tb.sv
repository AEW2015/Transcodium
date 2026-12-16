`timescale 1ns/1ps
// Offline tests for the 29-tile rate controller and the two input banks.
module av2_burst_tb;
    logic clk = 0, reset = 1;
    always #5 clk = !clk;

    logic commit = 0, thin_key, tight_inter;
    logic [18:0] length = 0;
    av2_budget budget (.*);

    logic key = 0, in_valid = 0, in_ready, out_valid, merge_sb, out_ready = 0;
    logic [312:0] in_data = 0, out_data;
    av2_superblock queue (.*);

    // Sum an independent shift register instead of duplicating the DUT's
    // circular index and running subtraction. A stalled tile never advances it.
    integer history [0:28];
    integer commits = 0;
    task automatic budget_step(input bit clear, push, input logic [18:0] bytes);
        integer expected;
        begin
            @(negedge clk);
            reset = clear;
            commit = push;
            length = bytes;
            @(posedge clk);
            #1;
            if (clear) begin
                for (int i=0; i<29; i++) history[i] = 0;
            end else if (push) begin
                for (int i=28; i>0; i--) history[i] = history[i-1];
                history[0] = bytes;
                commits++;
            end
            expected = 0;
            for (int i=0; i<29; i++) expected += history[i];
            if (budget.total !== expected[23:0] || thin_key !== (expected >= 614400)
                    || tight_inter !== (expected >= 704512))
                $fatal(1,"budget at commit %0d expected %0d got %0d flags %b%b",
                       commits,expected,budget.total,thin_key,tight_inter);
        end
    endtask

    // Score every accepted word. The sixteenth input commits the block.
    // The tag is valid on every output record, including a held last word.
    logic [312:0] expected_data [0:8191];
    logic expected_merge [0:511];
    integer written = 0, read_count = 0, held_cycles = 0, blocked = 0;
    integer merge_count = 0;
    logic held = 0;
    logic [313:0] held_value;
    task automatic queue_step(input bit clear, valid, is_key, ready,
                              input logic [312:0] data);
        integer base;
        begin
            @(negedge clk);
            commit = 0;
            reset = clear;
            in_valid = valid;
            in_data = data;
            key = is_key;
            out_ready = ready;
            #1;
            if (clear) begin
                if (in_ready !== 0) $fatal(1,"input accepted during reset");
                written = 0;
                read_count = 0;
                held = 0;
            end else begin
                if (held && (!out_valid || {merge_sb,out_data} !== held_value))
                    $fatal(1,"changed stalled output %0d",read_count);
                held = out_valid && !out_ready;
                if (held) begin
                    held_value = {merge_sb,out_data};
                    held_cycles++;
                end
                if (out_valid) begin
                    if (read_count/16 >= written/16)
                        $fatal(1,"uncommitted output %0d with %0d inputs",read_count,written);
                    if (out_data !== expected_data[read_count] ||
                        merge_sb !== expected_merge[read_count/16])
                        $fatal(1,"wrong data or merge tag at %0d",read_count);
                    if (out_ready) begin
                        if (merge_sb && read_count%16 == 0) merge_count++;
                        read_count++;
                    end
                end
                if (in_valid && !in_ready) blocked++;
                if (in_valid && in_ready) begin
                    expected_data[written] = data;
                    if (written%16 == 15) begin
                        base = written-15;
                        expected_merge[written/16] = !is_key;
                        for (int j=0; j<16; j++)
                            if (|expected_data[base+j]) expected_merge[written/16] = 0;
                    end
                    written++;
                end
                if (written-read_count > 33) $fatal(1,"accepted more than two banks plus output");
            end
            @(posedge clk);
            #1;
            if (clear && (out_valid !== 0 || merge_sb !== 0))
                $fatal(1,"reset left pending data");
        end
    endtask

    // Every possible first nonzero record, including leading DC bit 0 and
    // trailing AC bit 312. Alternate key/inter metadata at bank boundaries.
    function automatic logic [312:0] sample(input integer index);
        integer mode, pos;
        begin
            mode = (index/16)%20;
            pos = index%16;
            sample = 0;
            if (mode == 18) sample = {9{32'(index)}} | (313'(index) << 280);
            if (mode < 16 && mode == pos)
                sample[pos == 15 ? 312 : pos*19] = 1;
        end
    endfunction

    logic [31:0] random_bits = 32'h477200;
    task automatic randomize_bits;
        random_bits = random_bits ^ (random_bits << 13);
        random_bits = random_bits ^ (random_bits >> 17);
        random_bits = random_bits ^ (random_bits << 5);
    endtask

    logic offered;
    integer previous;
    initial begin
        #2000000;
        $fatal(1,"simulation timeout");
    end
    initial begin
        budget_step(1,1,19'h7ffff);
        budget_step(0,1,389999);
        budget_step(0,1,224400);  // 614399
        budget_step(0,1,1);       // 614400
        budget_step(0,1,90111);   // 704511
        budget_step(0,1,1);       // 704512
        repeat (24) budget_step(0,1,0);
        repeat (8) budget_step(0,0,19'h7ffff);
        budget_step(0,1,1);       // 30th commit drops 389999
        repeat (60) budget_step(0,1,19'h7ffff);
        repeat (2000) begin
            randomize_bits();
            budget_step(random_bits[27:22] == 0,random_bits[20],random_bits[18:0]);
        end
        $display("AV2_BUDGET_PASS commits=%0d",commits);

        queue_step(1,1,0,1,313'd1);
        repeat (15) queue_step(0,1,0,1,313'd1);
        repeat (16) queue_step(0,0,0,1,0);
        queue_step(1,1,0,1,313'd1);  // discard a partial bank
        repeat (32) queue_step(0,1,0,0,0);
        repeat (8) queue_step(0,1,1,0,313'd42);
        if (written != 32 || !held) $fatal(1,"two full banks must block input");
        // Hold the last record of bank 0 while rewriting its entire memory.
        repeat (15) queue_step(0,1,1,1,313'd42);
        repeat (16) queue_step(0,1,1,0,313'd42);
        if (written != 48 || read_count != 15 || !held)
            $fatal(1,"registered output did not release its bank");
        queue_step(1,0,0,1,0);  // cancel committed banks and a stalled output

        offered = 0;
        while (read_count < 8160) begin
            randomize_bits();
            offered = written < 8160 && (offered || random_bits[1:0] != 0);
            previous = written;
            queue_step(0,offered,(written/16)%20 == 17,random_bits[4],sample(written));
            if (previous != written) offered = 0;
        end
        repeat (8) queue_step(0,0,0,1,0);
        // Modes 16 and 19 in each full set of 20 merge. One earlier held
        // transaction also transferred its first record before cancellation.
        if (merge_count != 51 || blocked == 0 || held_cycles == 0)
            $fatal(1,"insufficient queue coverage, merges=%0d",merge_count);
        $display("AV2_SUPERBLOCK_PASS records=%0d blocked=%0d held=%0d",
                 read_count,blocked,held_cycles);
        $finish;
    end
endmodule
