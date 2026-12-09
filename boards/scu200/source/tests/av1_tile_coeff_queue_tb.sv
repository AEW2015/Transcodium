`timescale 1ns/1ps

module av1_tile_coeff_queue_tb #(parameter int SLOTS = 2);
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic in_block_valid = 0, in_block_ready;
    logic [10:0] in_block_x, in_block_y;
    logic in_row_valid = 0, in_row_ready, commit = 0;
    logic [287:0] in_row;
    logic out_block_valid, out_block_ready = 0;
    logic [10:0] out_block_x, out_block_y;
    logic out_row_valid, out_row_ready = 0;
    logic [287:0] out_row;
    logic retire = 0, empty;
    av1_tile_coeff_queue #(.BLOCK_SLOTS(SLOTS)) dut (.*);

    function automatic logic [287:0] pattern(input int block_number, row);
        for (int i=0; i<9; i++) pattern[32*i+:32] = {8'(i),8'(block_number),16'(row)};
    endfunction

    task automatic write_block(input int block_number);
        in_block_x = 11'(16*block_number);
        in_block_y = 11'(64*block_number);
        in_block_valid = 1;
        @(posedge clk);
        if (!in_block_ready) $fatal(1,"Missing block credit for block %0d",block_number);
        @(negedge clk);
        in_block_valid = 0;
        for (int row=0; row<32; row++) begin
            repeat (row%2) @(negedge clk);
            in_row = pattern(block_number,row);
            in_row_valid = 1;
            @(posedge clk);
            if (!in_row_ready) $fatal(1,"Missing row credit for block %0d row %0d",block_number,row);
            @(negedge clk);
            in_row_valid = 0;
        end
        if (in_row_ready) $fatal(1,"Accepted more than 32 rows");
    endtask

    task automatic read_block(input int block_number);
        repeat (3) begin
            @(negedge clk);
            if (!out_block_valid || out_block_x != 11'(16*block_number) ||
                out_block_y != 11'(64*block_number))
                $fatal(1,"Wrong queued metadata for block %0d",block_number);
        end
        out_block_ready = 1;
        @(negedge clk);
        out_block_ready = 0;
        for (int row=0; row<32; row++) begin
            while (!out_row_valid) @(negedge clk);
            repeat ((row+1)%3) begin
                @(negedge clk);
                if (!out_row_valid || out_row !== pattern(block_number,row))
                    $fatal(1,"Unstable block %0d row %0d under stalls",block_number,row);
            end
            if (out_row !== pattern(block_number,row))
                $fatal(1,"Wrong data for block %0d row %0d",block_number,row);
            out_row_ready = 1;
            @(negedge clk);
            out_row_ready = 0;
        end
        if (out_row_valid || out_block_valid || empty)
            $fatal(1,"The block must keep its credit until syntax retirement");
    endtask

    task automatic publish_or_retire(input bit publish, pop);
        commit = publish;
        retire = pop;
        @(negedge clk);
        commit = 0;
        retire = 0;
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        write_block(0);
        if (out_block_valid || empty) $fatal(1,"An uncommitted block became visible");
        publish_or_retire(1,0);
        for (int block=1; block<SLOTS; block++) begin
            write_block(block);
            publish_or_retire(1,0);
        end
        if (in_block_ready) $fatal(1,"Granted credit while the queue was full");
        read_block(0);
        if (in_block_ready) $fatal(1,"Granted early credit before retirement");
        publish_or_retire(0,1);
        fork
            read_block(1);
            write_block(SLOTS);
        join
        publish_or_retire(1,1);
        for (int block=2; block<=SLOTS; block++) begin
            read_block(block);
            publish_or_retire(0,1);
        end
        if (!empty || out_block_valid) $fatal(1,"Unbalanced simultaneous commit and retire");

        write_block(SLOTS+1);
        publish_or_retire(1,0);
        write_block(SLOTS+2);
        reset = 1;
        @(negedge clk);
        reset = 0;
        @(negedge clk);
        if (!empty || !in_block_ready || out_block_valid || out_row_valid)
            $fatal(1,"Failed to discard buffered blocks on reset");
        write_block(SLOTS+3);
        publish_or_retire(1,0);
        read_block(SLOTS+3);
        publish_or_retire(0,1);
        if (!empty) $fatal(1,"Queue did not empty after recovery");
        $display("AV1_TILE_COEFF_QUEUE_PASS blocks=%0d row_stalls=1 same_cycle_commit_retire=1 reset_recovery=1 slots=%0d",
                 SLOTS+2, SLOTS);
        $finish;
    end

    initial begin
        #10000;
        $fatal(1,"Coefficient queue watchdog");
    end
endmodule
