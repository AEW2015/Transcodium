`timescale 1ns/1ps

module av1_intra_edges_tb #(parameter int N = 16);
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic commit_valid = 0, lookup_valid = 0, lookup_ready, edges_valid, edges_ready = 0;
    logic [10:0] commit_x, commit_y, lookup_x, lookup_y;
    logic above_available, left_available;
    logic [8*N-1:0] bottom_pixels, right_pixels, above_pixels, left_pixels;
    int previous_x, previous_y, visited = 0;
    av1_intra_edges #(.N(N)) dut (.*);

    function automatic logic [8*N-1:0] edge_pattern(input int x, y, axis);
        for (int lane=0; lane<N; lane++)
            edge_pattern[8*lane+:8] = 8'(x/16*5 + y/16*39 + axis*61 + lane);
    endfunction

    task automatic visit(input int x, y, tile_x);
        logic [8*N-1:0] above_expected, left_expected;
        if (!lookup_ready) $fatal(1,"Edge cache did not retire the previous lookup");
        lookup_valid = 1;
        lookup_x = 11'(x);
        lookup_y = 11'(y);
        above_available = y != 0;
        left_available = x != tile_x;
        above_expected = above_available ? edge_pattern(x,y-16,0) : {N{8'd127}};
        left_expected = left_available ? edge_pattern(x-16,y,1) : {N{8'd129}};
        if (visited) begin
            commit_valid = 1;
            commit_x = 11'(previous_x);
            commit_y = 11'(previous_y);
            bottom_pixels = edge_pattern(previous_x,previous_y,0);
            right_pixels = edge_pattern(previous_x,previous_y,1);
        end
        @(negedge clk);
        lookup_valid = 0;
        commit_valid = 0;
        repeat (2) begin
            if (!edges_valid || above_pixels !== above_expected || left_pixels !== left_expected)
                $fatal(1,"Wrong cached edge x=%0d y=%0d tile=%0d",x,y,tile_x);
            @(negedge clk);
        end
        edges_ready = 1;
        @(negedge clk);
        edges_ready = 0;
        previous_x = x;
        previous_y = y;
        visited++;
    endtask

    initial begin
        repeat (5) @(negedge clk);
        reset = 0;
        @(negedge clk);
        for (int tile=0; tile<2; tile++)
            for (int sb_y=0; sb_y<1080; sb_y+=64)
                for (int sb_x=tile*1024; sb_x<(tile ? 1920 : 1024); sb_x+=64)
                    for (int i=0; i<16; i++) begin
                        int x, y;
                        x = sb_x + 16*(2*((i/4)%2) + i%2);
                        y = sb_y + 16*(2*(i/8) + (i/2)%2);
                        if (y < 1080) visit(x,y,tile*1024);
                    end
        if (visited != 8160) $fatal(1,"Incomplete 1080p edge traversal");
        $display("AV1_INTRA_EDGES_PASS size=%0d blocks=%0d",N,visited);
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1,"AV1 intra edges watchdog");
    end
endmodule
