`timescale 1ns/1ps

module av1_intra_mode_select_tb;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic start_valid = 0, start_ready, above_available, left_available;
    logic [127:0] above_pixels, left_pixels;
    logic [4:0] visible_rows;
    logic row_valid = 0, row_ready;
    logic [127:0] source_row;
    logic mode_valid, mode_ready = 0;
    logic [1:0] mode;
    logic [7:0] dc_pixel;
    av1_intra_mode_select dut (.*);

    task automatic check(input int id, pattern, rows, input bit top, left,
                         input logic [1:0] expected_mode, input logic [7:0] expected_dc);
        if (!start_ready) $fatal(1,"Previous mode result not released");
        start_valid = 1;
        visible_rows = 5'(rows);
        above_available = top;
        left_available = left;
        for (int i=0; i<16; i++) begin
            above_pixels[8*i+:8] = 8'(64+i*8);
            left_pixels[8*i+:8] = 8'(32+i*8);
        end
        @(negedge clk);
        start_valid = 0;
        above_pixels = '0;
        left_pixels = '0;
        for (int y=0; y<rows; y++) begin
            if (y%3 == 0) @(negedge clk);
            if (!row_ready) $fatal(1,"Mode decision did not accept row %0d",y);
            for (int x=0; x<16; x++)
                case (pattern)
                    1: source_row[8*x+:8] = 8'(64+x*8);
                    2: source_row[8*x+:8] = 8'(32+y*8);
                    default: source_row[8*x+:8] = expected_dc;
                endcase
            row_valid = 1;
            @(negedge clk);
            row_valid = 0;
        end
        repeat (4) begin
            @(negedge clk);
            if (!mode_valid || mode != expected_mode || dc_pixel != expected_dc)
                $fatal(1,"Intra case %0d expects mode=%0d dc=%0d, got %0d %0d",
                       id,expected_mode,expected_dc,mode,dc_pixel);
        end
        mode_ready = 1;
        @(negedge clk);
        mode_ready = 0;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        @(negedge clk);
        check(0,0,16,1,1,0,108);
        check(1,1,16,1,1,1,108);
        check(2,2,8,1,1,2,108);
        check(3,1,16,1,0,0,124);
        check(4,2,16,0,1,0,92);
        check(5,0,16,0,0,0,128);
        $display("AV1_INTRA_MODE_PASS blocks=6");
        $finish;
    end
endmodule
