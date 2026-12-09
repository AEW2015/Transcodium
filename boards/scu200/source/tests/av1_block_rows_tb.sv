`timescale 1ns/1ps

module av1_block_rows_tb #(parameter int N = 16, parameter bit PACKED_ROWS = 0);
    localparam int RI = $clog2(N);
    localparam logic [63:0] SOURCE = 64'h84001000, LAST = 64'h84401000;
    localparam int PITCH_BYTES = 64;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic start_valid = 0, start_ready, inter;
    logic [63:0] source_address, reference_address;
    logic [15:0] pitch = PITCH_BYTES;
    logic [RI:0] visible_rows;
    logic [7:0] dc_pixel = 113;
    logic read_valid, read_ready, response_valid, response_error, response_ready;
    logic [63:0] read_address, accepted_address;
    logic [31:0] response_word;
    logic [127:0] response_source_pixels, response_reference_pixels;
    logic row_valid, row_ready, result_valid, result_good, result_ready = 0;
    logic [RI-1:0] row_index;
    logic [8*N-1:0] source_row, prediction_row;
    int tick, delay_left, reads;
    logic pending, inject_failure = 0;
    av1_block_rows #(.N(N), .PACKED_ROWS(PACKED_ROWS)) dut (.*);

    function automatic logic [31:0] word_value(input bit reference_word, input int row, word_index);
        return {reference_word, 7'b0, 8'(row), 8'(word_index), 8'(row*7+word_index)};
    endfunction

    assign read_ready = !reset && !pending && tick%4 != 0;
    assign response_valid = pending && delay_left == 0;
    assign response_error = response_valid && inject_failure;
    always_comb begin
        int offset;
        offset = (accepted_address >= LAST) ? int'(accepted_address - LAST) : int'(accepted_address - SOURCE);
        response_word = PACKED_ROWS ? 32'hfeedface :
                        word_value(accepted_address >= LAST, offset/PITCH_BYTES, (offset%PITCH_BYTES)/4);
        for (int word_index=0; word_index<4; word_index++) begin
            response_source_pixels[32*word_index+:32] = word_value(0,offset/PITCH_BYTES,word_index);
            response_reference_pixels[32*word_index+:32] = word_value(1,offset/PITCH_BYTES,word_index);
        end
    end
    always @(posedge clk) begin
        if (reset) begin
            tick <= 0;
            pending <= 0;
            reads <= 0;
        end else begin
            tick <= tick + 1;
            if (read_valid && read_ready) begin
                if (PACKED_ROWS && (read_address >= LAST || (read_address-SOURCE)%PITCH_BYTES != 0))
                    $fatal(1,"Unexpected packed row request %h",read_address);
                accepted_address <= read_address;
                pending <= 1;
                delay_left <= tick%5 + 1;
                reads <= reads + 1;
            end else if (pending && delay_left != 0) delay_left <= delay_left - 1;
            else if (response_valid && response_ready) pending <= 0;
        end
    end

    task automatic run_block(input bit use_last, bad_address, bad_response, input int rows);
        int seen, reads_before, actual_row, expected_reads;
        bit valid_block;
        logic [8*N-1:0] expected_src, expected_pred;
        valid_block = !(bad_address || bad_response);
        if (!start_ready) $fatal(1,"Block reader did not retire");
        reads_before = reads;
        visible_rows = (RI+1)'(rows);
        source_address = SOURCE + 64'(bad_address);
        reference_address = LAST;
        inter = use_last;
        inject_failure = bad_response;
        start_valid = 1;
        @(negedge clk);
        start_valid = 0;
        seen = 0;
        while (!result_valid) begin
            row_ready = tick%7 != 0;
            @(posedge clk);
            if (row_valid) begin
                actual_row = seen < rows ? seen : rows - 1;
                for (int word_index=0; word_index<N/4; word_index++) begin
                    expected_src[32*word_index+:32] = word_value(0,actual_row,word_index);
                    expected_pred[32*word_index+:32] = use_last ?
                        word_value(1,actual_row,word_index) : {4{dc_pixel}};
                end
                if (!valid_block || row_index != seen || source_row !== expected_src ||
                    prediction_row !== expected_pred)
                    $fatal(1,"Bad transform input row %0d inter=%b",seen,use_last);
                if (row_ready) seen++;
            end
            @(negedge clk);
        end
        row_ready = 0;
        expected_reads = bad_address ? 0 : bad_response ? 1 :
                         PACKED_ROWS ? rows : rows*(N/4)*(use_last ? 2 : 1);
        if (result_good != valid_block || seen != (valid_block ? N : 0) ||
            reads - reads_before != expected_reads)
            $fatal(1,"Invalid result rows=%0d reads=%0d",seen,reads-reads_before);
        result_ready = 1;
        @(negedge clk);
        result_ready = 0;
    endtask

    initial begin
        row_ready = 0;
        repeat (5) @(negedge clk);
        reset = 0;
        @(negedge clk);
        run_block(0,0,0,N);
        run_block(1,0,0,N/2);
        run_block(1,1,0,N);
        run_block(1,0,1,N);
        run_block(1,0,0,N);
        $display("AV1_BLOCK_ROWS_PASS size=%0d valid=3 rejected=2",N);
        if (PACKED_ROWS) $display("AV1_BLOCK_PACKED_ROWS_PASS size=%0d read_requests_per_visible_row=1",N);
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1,"AV1 block rows watchdog");
    end
endmodule
