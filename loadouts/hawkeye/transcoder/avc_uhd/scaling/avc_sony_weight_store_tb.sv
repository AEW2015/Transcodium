`timescale 1ns/1ps

module avc_sony_weight_store_tb;
    localparam int COUNT = 224;
    logic clk = 0, reset = 1, picture_busy = 0;
    logic load_valid = 0, load_ready, weight_valid = 0, weight_ready;
    logic [7:0] load_pps, read_pps, weight_value, result_weight;
    logic [2:0] weight_list, read_list;
    logic [5:0] weight_raster_index, read_raster_index;
    logic finish_valid = 0, finish_ready, parser_error = 0;
    logic load_result_valid, load_result_ready = 0, load_error;
    logic read_valid = 0, read_ready, result_valid, result_ready = 0, read_error;
    logic [16:0] vectors [2*COUNT];
    string input_file;

    avc_sony_weight_store dut (.*);
    always #5 clk = ~clk;

    task automatic start_load(input logic [7:0] pps);
        @(negedge clk);
        load_valid = 1;
        load_pps = pps;
        @(posedge clk);
        if (!load_ready) $fatal(1, "PPS load was blocked");
        @(negedge clk);
        load_valid = 0;
    endtask

    task automatic put_weight(input logic [16:0] entry);
        @(negedge clk);
        weight_valid = 1;
        {weight_list, weight_raster_index, weight_value} = entry;
        @(posedge clk);
        if (!weight_ready) $fatal(1, "active PPS load rejected a weight");
        @(negedge clk);
        weight_valid = 0;
    endtask

    task automatic load_result(input bit error);
        if (!load_result_valid || load_error !== error || load_ready)
            $fatal(1, "unexpected PPS load result");
        load_result_ready = 1;
        @(negedge clk);
        load_result_ready = 0;
    endtask

    task automatic publish(input bit failed_parse, expected_error, hold_while_picture);
        @(negedge clk);
        finish_valid = 1;
        parser_error = failed_parse;
        if (hold_while_picture) begin
            picture_busy = 1;
            repeat (3) begin
                @(posedge clk);
                if (finish_ready || load_result_valid) $fatal(1, "weights published during an active picture");
            end
            @(negedge clk);
            picture_busy = 0;
        end
        @(posedge clk);
        if (!finish_ready) $fatal(1, "complete PPS load was blocked");
        @(negedge clk);
        finish_valid = 0;
        load_result(expected_error);
    endtask

    task automatic verify_weight(input logic [7:0] pps, input logic [16:0] entry, input bit error);
        @(negedge clk);
        read_valid = 1;
        read_pps = pps;
        {read_list, read_raster_index} = entry[16:8];
        @(posedge clk);
        if (!read_ready) $fatal(1, "weight request was blocked");
        @(negedge clk);
        read_valid = 0;
        repeat (2) begin
            @(posedge clk);
            if (!result_valid || read_error !== error || result_weight !== (error ? 8'd0 : entry[7:0]))
                $fatal(1, "weight mismatch for PPS %0d list/index %h", pps, entry[16:8]);
        end
        @(negedge clk);
        result_ready = 1;
        @(negedge clk);
        result_ready = 0;
    endtask

    initial begin
        if (!$value$plusargs("VECTORS=%s", input_file)) $fatal(1, "Sony weights are required");
        $readmemh(input_file, vectors);
        repeat (2) @(negedge clk);
        reset = 0;
        verify_weight(2, vectors[0], 1);
        verify_weight(3, vectors[COUNT], 1);
        start_load(1);
        load_result(1);

        for (int set = 0; set < 2; set++) begin
            start_load(8'(2 + set));
            for (int index = 0; index < COUNT; index++) put_weight(vectors[COUNT*set+index]);
            verify_weight(8'(2 + set), vectors[COUNT*set], 1);
            publish(0, 0, 1);
        end
        for (int set = 0; set < 2; set++)
            for (int index = 0; index < COUNT; index++) verify_weight(8'(2 + set), vectors[COUNT*set+index], 0);

        start_load(2);
        put_weight(vectors[0] ^ 17'd1);
        put_weight(vectors[0]);
        for (int index = 1; index < COUNT; index++) put_weight(vectors[index]);
        publish(0, 1, 0);
        verify_weight(2, vectors[0], 0);

        start_load(3);
        put_weight(vectors[COUNT]);
        publish(1, 1, 0);
        verify_weight(3, vectors[COUNT], 0);
        verify_weight(2, {3'd0, 6'd16, 8'd0}, 1);
        verify_weight(4, vectors[0], 1);

        start_load(2);
        for (int index = 0; index < COUNT; index++) put_weight(vectors[index] ^ 17'd255);
        verify_weight(2, vectors[0], 0);
        publish(0, 0, 1);
        verify_weight(2, vectors[0] ^ 17'd255, 0);
        verify_weight(3, vectors[COUNT], 0);
        $display("TEST_PASS avc_sony_weight_store original_weights=448");
        $finish;
    end
endmodule
