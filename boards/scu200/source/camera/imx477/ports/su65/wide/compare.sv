`timescale 1ns/1ps
module exercise #(parameter FAST=0) (
    input logic clk, reset, start_valid, result_ready, chroma, inter, stall,
    input logic [7:0] dc_pixel,
    input logic [2047:0] source, prediction,
    input logic [4:0] bad_row,
    output logic start_ready, result_valid, result_good,
    output logic [11:0] bottom_sum, right_sum
);
    wire [63:0] source_address = chroma ? 64'h847c0128 : 64'h843abcd0;
    wire [14:0] round_dc=37, round_ac=43, quant_dc=885, quant_ac=753, dequant_dc=74, dequant_ac=87;
    wire read_valid, response_ready, write_valid, level_valid;
    wire [3:0] write_col, write_row;
    wire [31:0] write_word;
    wire [287:0] level_values;
    wire [63:0] read_address;
    logic [31:0] lfsr;
    logic pending;
    logic [4:0] y;
    wire read_ready = !pending && (!stall || lfsr[4]);
    wire response_valid = pending && (!stall || lfsr[27]);
    wire response_error = bad_row==y;
    wire [127:0] response_source_pixels = source[128*y+:128];
    wire [127:0] response_reference_pixels = prediction[128*y+:128];
    wire write_ready = !stall || (lfsr[14] && lfsr[21]);
    wire level_ready = !stall || (lfsr[2] && lfsr[9]);

    if (FAST==1) begin : wide
        av1_block_recon_ddr dut(.*);
    end else begin : serial
        serial_reference dut(.*);
    end

    logic [31:0] words [0:63];
    logic [287:0] levels [0:15];
    logic [39:0] stalled_word;
    logic [287:0] stalled_levels;
    logic [63:0] stalled_read;
    logic held_word, held_level, held_read;
    integer cycles, word_count, row_count;
    integer width, x;
    always @(posedge clk) begin
        if (reset) begin
            lfsr <= FAST==1 ? 32'h35478ca9 : 32'h9182cfea;
            pending <= 0;
            held_word <= 0;
            held_level <= 0;
            held_read <= 0;
        end else begin
            lfsr <= {lfsr[30:0], lfsr[31]^lfsr[21]^lfsr[1]^lfsr[0]};
            if (start_valid && start_ready) begin
                cycles <= 0;
                word_count <= 0;
                row_count <= 0;
                width <= chroma ? 8 : 16;
                x <= 0;
                y <= 0;
                pending <= 0;
            end else if (!result_valid) cycles <= cycles+1;

            if (held_read && (!read_valid || read_address!==stalled_read)) $fatal(1,"read changed during stall");
            if (held_word && (!write_valid || {write_row,write_col,write_word}!==stalled_word))
                $fatal(1,"pixel output changed during stall");
            if (held_level && (!level_valid || level_values!==stalled_levels))
                $fatal(1,"level output changed during stall");
            held_read <= read_valid && !read_ready;
            held_word <= write_valid && !write_ready;
            held_level <= level_valid && !level_ready;
            stalled_word <= {write_row,write_col,write_word};
            stalled_levels <= level_values;
            stalled_read <= read_address;
            if (read_valid && read_ready) begin
                if (read_address !== source_address + y*(chroma ? 64'd1024 : 64'd2048))
                    $fatal(1,"row address mismatch for row %d",y);
                pending <= 1;
            end
            if (response_valid && response_ready) begin
                pending <= 0;
                y <= y+1'b1;
            end
            if (write_valid && write_ready) begin
                if (row_count != 32'(write_row) || x != 32'(write_col) || x >= width || ^write_word===1'bx)
                    $fatal(1,"pixel order/data mismatch at row %d column %d",write_row,write_col);
                words[word_count] <= write_word;
                word_count <= word_count+1;
                x <= x+4;
            end
            if (level_valid && level_ready) begin
                if (x != width || ^level_values===1'bx || (chroma && |level_values[287:144]))
                    $fatal(1,"bad levels at row %d",row_count);
                levels[row_count] <= level_values;
                row_count <= row_count+1;
                x <= 0;
            end
            if (result_valid) begin
                if (result_good !== (bad_row==31)) $fatal(1,"unexpected result status");
                if (result_good && (32'(y)!=width || word_count!=width*width/4 || row_count!=width))
                    $fatal(1,"bad block extent");
                if (!result_good && (word_count!=0 || row_count!=0)) $fatal(1,"output after read error");
            end
        end
    end
endmodule

module compare;
    logic clk=0, reset=1, start_valid=0, result_ready=0, chroma, inter, stall;
    always #2.5 clk = ~clk;
    logic [7:0] dc_pixel;
    logic [2047:0] source, prediction;
    logic [4:0] bad_row;
    wire [1:0] ready, done, good;
    wire [11:0] bottom [0:1], right_edge [0:1];
    exercise #(.FAST(0)) serial(.start_ready(ready[0]), .result_valid(done[0]), .result_good(good[0]),
                              .bottom_sum(bottom[0]), .right_sum(right_edge[0]), .*);
    exercise #(.FAST(1)) wide(.start_ready(ready[1]), .result_valid(done[1]), .result_good(good[1]),
                            .bottom_sum(bottom[1]), .right_sum(right_edge[1]), .*);

    integer seed=128507, tests=16, total_pixels=0, total_rows=0;
    integer wide_y,wide_uv,serial_y,serial_uv;
    task automatic trial(input integer idx, input logic abort);
        integer elapsed;
        begin
            chroma=idx[0];
            inter=idx[1];
            stall=idx>=4;
            bad_row=(idx%29==11) ? (chroma ? 5'd5 : 5'd14) : 5'd31;
            dc_pixel=8'($random(seed));
            for (int j=0;j<64;j++) begin
                source[32*j+:32] = $random(seed);
                prediction[32*j+:32] = $random(seed);
            end
            case (idx)
                4,5: begin source='1; dc_pixel=0; end
                6,7: begin source='0; prediction='1; end
                8,9: begin source={256{dc_pixel}}; end
                10,12: begin source={128{16'hff00}}; prediction={128{16'h00ff}}; end
                default: ;
            endcase
            if (ready!==2'b11) $fatal(1,"worker not ready");
            start_valid=1;
            @(negedge clk);
            start_valid=0;
            if (abort) begin
                repeat (230) @(negedge clk);
                reset=1;
                repeat (2) @(negedge clk);
                reset=0;
                @(negedge clk);
            end else begin
                elapsed=0;
                while (done!==2'b11 && elapsed<10000) begin
                    @(negedge clk);
                    elapsed=elapsed+1;
                end
                if (done!==2'b11) $fatal(1,"timeout block %d",idx);
                if (good[0]!==good[1] || bottom[0]!==bottom[1] || right_edge[0]!==right_edge[1])
                    $fatal(1,"block=%0d good=%b bottom=%d/%d right=%d/%d",idx,good,bottom[0],bottom[1],right_edge[0],right_edge[1]);
                for (int j=0;j<serial.word_count;j++)
                    if (serial.words[j]!==wide.words[j])
                        $fatal(1,"block=%0d word=%0d got=%h want=%h",idx,j,wide.words[j],serial.words[j]);
                for (int j=0;j<serial.row_count;j++)
                    if (serial.levels[j]!==wide.levels[j])
                        $fatal(1,"block=%0d row=%0d levels got=%h want=%h",idx,j,wide.levels[j],serial.levels[j]);
                total_pixels = total_pixels+4*serial.word_count;
                total_rows = total_rows+serial.row_count;
                if (!stall) begin
                    if (chroma) begin wide_uv=wide.cycles; serial_uv=serial.cycles; end
                    else begin wide_y=wide.cycles; serial_y=serial.cycles; end
                end
                result_ready=1;
                @(negedge clk);
                result_ready=0;
            end
        end
    endtask

    initial begin
        if ($value$plusargs("tests=%d",tests)) $display("running %d blocks",tests);
        repeat (3) @(negedge clk);
        reset=0;
        @(negedge clk);
        trial(0,1);
        for (int i=0;i<tests;i++) trial(i,0);
        $display("PASS blocks=%0d pixels=%0d level_rows=%0d serial_y=%0d serial_uv=%0d wide_y=%0d wide_uv=%0d",
                 tests,total_pixels,total_rows,serial_y,serial_uv,wide_y,wide_uv);
        $finish;
    end
endmodule
