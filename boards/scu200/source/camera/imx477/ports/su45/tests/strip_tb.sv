`timescale 1ns/1ps
// Exercise the strip RAM directly. The oracle is one uncompressed planar
// frame. No address, slot or accumulator state is taken from the DUT.
module strip_tb;
    localparam integer Y = 1920*1088/4, WORDS = Y*3/2, GROUP = WORDS/68;
    logic clk = 0, reset = 1, pixel_valid, pixel_ready, invalid, complete;
    logic [1:0] pixel_plane, plane;
    logic [10:0] pixel_x, pixel_y, block_x, block_y;
    logic [31:0] pixel_data;
    logic start, row_valid, release_strip, block_available;
    logic [127:0] pixels;
    strip_store dut (.*);
    always #2 clk = !clk;

    logic [31:0] image [0:WORDS-1];
    integer seed, test, cycles, accepted, released, concurrent_rw;
    integer blocked, waiting, y_rows, uv_means;
    logic [479:0] boundaries;

    // The first four rows can use the two spare columns. Each previously
    // consumed superblock frees room for another pair of rows.
    always @(posedge clk) begin
        if (reset) begin
            cycles = 0; accepted = 0; released = 0; concurrent_rw = 0;
            blocked = 0; waiting = 0; boundaries = 0;
        end else begin
            cycles = cycles + 1;
            if (cycles > 2000000) $fatal(1, "Timeout at block %0d,%0d", block_x, block_y);
            if (invalid !== 0 || complete !== (accepted == WORDS))
                $fatal(1, "Input status at word %0d, invalid=%b complete=%b", accepted, invalid, complete);
            if (block_available !== (accepted >= (block_y/16+1)*GROUP))
                $fatal(1, "Availability at y=%0d after %0d words", block_y, accepted);
            if (pixel_valid) begin
                if (pixel_ready !== (pixel_plane != 0 ||
                    pixel_y < (released+1)*64 + 4 + 2*(block_x/64)))
                    $fatal(1, "Bad ready at pixel %0d,%0d plane %0d block %0d,%0d",
                           pixel_x, pixel_y, pixel_plane, block_x, block_y);
                if (pixel_ready) begin
                    accepted = accepted + 1;
                    if (row_valid) concurrent_rw = concurrent_rw + 1;
                end else begin
                    if (pixel_x != 0 || pixel_y != (released+1)*64 + 4 + 2*(block_x/64))
                        $fatal(1, "Stall inside a writable row");
                    boundaries[released*30 + block_x/64] = 1;
                    blocked = blocked + 1;
                end
            end
            if (release_strip) released = released + 1;
        end
    end

    // Tasks change the interface only on falling edges. Hold every offered
    // word, including its coordinates, for the whole duration of a stall.
    task automatic send(input integer p, x, y);
        pixel_valid = 1;
        pixel_plane = p;
        pixel_x = x;
        pixel_y = y;
        pixel_data = image[(p == 0 ? 0 : p == 1 ? Y : Y+Y/4) + y*(p ? 240 : 480) + x/4];
        do @(posedge clk); while (!pixel_ready);
        @(negedge clk);
    endtask

    task automatic write_frame;
        for (integer g=0; g<68; g=g+1) begin
            if (test == 0) begin
                // Maximum-rate imx477_av1_source ordering. Use random data
                // even in the bottom eight rows to detect address aliases.
                for (integer y=16*g; y<16*g+16; y=y+1)
                    for (integer x=0; x<1920; x=x+4) begin
                        send(0,x,y);
                        if (y%2 && x%8 == 4) begin
                            send(1,x/2-2,y/2);
                            send(2,x/2-2,y/2);
                        end
                    end
            end else begin
                // Rotate the last plane that makes a 16-row group valid.
                for (integer i=0; i<3; i=i+1) begin
                    integer p, h;
                    p = (g+i)%3;
                    h = p ? 8 : 16;
                    for (integer y=g*h; y<(g+1)*h; y=y+1) begin
                        pixel_valid = 0;
                        repeat ($urandom_range(7)) @(negedge clk);
                        for (integer x=0; x<(p ? 960 : 1920); x=x+4)
                            send(p,x,y);
                    end
                end
            end
        end
        pixel_valid = 0;
    endtask

    function automatic [127:0] expected(input integer row);
        integer idx, sum;
        if (plane == 0) begin
            idx = (block_y+row)*480 + block_x/4;
            expected = {image[idx+3],image[idx+2],image[idx+1],image[idx]};
        end else begin
            sum = 0;
            for (integer y=0; y<8; y=y+1)
                for (integer x=0; x<8; x=x+1) begin
                    idx = (plane == 1 ? Y : Y+Y/4) + (block_y/2+y)*240 + block_x/8+x/4;
                    sum = sum + image[idx][8*(x%4)+:8];
                end
            expected = (sum+32)/64;
        end
    endfunction

    task automatic read_plane(input integer p);
        logic [127:0] ref_row;
        plane = p;
        start = 1;
        @(negedge clk);
        start = 0;
        if (row_valid !== 0) $fatal(1, "Row on start");
        @(negedge clk);
        if (row_valid !== 0) $fatal(1, "Early row");
        for (integer r=0; r<(p ? 1 : 16); r=r+1) begin
            @(negedge clk);
            ref_row = expected(r);
            if (row_valid !== 1 || pixels !== ref_row)
                $fatal(1, "Block %0d,%0d plane=%0d row=%0d got=%h expected=%h valid=%b",
                       block_x, block_y, p, r, pixels, ref_row, row_valid);
            if (p == 0) y_rows = y_rows + 1;
            else uv_means = uv_means + 1;
        end
        @(negedge clk);
        if (row_valid !== 0) $fatal(1, "Extra row");
    endtask

    task automatic read_frame;
        y_rows = 0; uv_means = 0;
        for (integer s=0; s<17; s=s+1)
            for (integer col=0; col<30; col=col+1)
                for (integer sub=0; sub<16; sub=sub+1) begin
                    // AV1 quadrant order within each 64x64 superblock.
                    block_x = 64*col + 32*sub[2] + 16*sub[0];
                    block_y = 64*s + 32*sub[3] + 16*sub[1];
                    @(negedge clk);
                    // Delay the lower half until the writer has exhausted
                    // every freed row pair, then keep reading the old data.
                    if (test == 0 && sub == 8 && s < 16)
                        while (!boundaries[30*s+col]) @(negedge clk);
                    while (!block_available) begin
                        waiting = waiting + 1;
                        @(negedge clk);
                    end
                    for (integer p=0; p<3; p=p+1) read_plane(p);
                    if (col == 29 && sub == 15) begin
                        release_strip = 1;
                        @(negedge clk);
                        release_strip = 0;
                    end
                end
    endtask

    initial begin
        if (!$value$plusargs("seed=%d", seed)) seed = 454771;
        $display("SU45 strip_store seed=%0d", seed);
        seed = $urandom(seed);
        for (test=0; test<2; test=test+1) begin
            reset = 1; pixel_valid = 0; start = 0; release_strip = 0;
            pixel_plane = 0; pixel_x = 0; pixel_y = 0; pixel_data = 0;
            block_x = 0; block_y = 0; plane = 0;
            for (integer i=0; i<WORDS; i=i+1) image[i] = $urandom;
            // Extreme sums and half-way rounding at opposite ends of each
            // chroma row. Swap U/V values every group to expose stale slots.
            for (integer g=0; g<68; g=g+1)
                for (integer p=0; p<2; p=p+1) begin
                    integer base;
                    base = Y + p*(Y/4) + g*8*240;
                    for (integer row=base; row<base+8*240; row=row+240) begin
                        image[row] = {32{g[0] ^ p[0]}};
                        image[row+1] = image[row];
                        image[row+238] = 0;
                        image[row+239] = 0;
                    end
                    image[base+238] = 31 + (g[0] ^ p[0]);
                end
            repeat (3) @(negedge clk);
            reset = 0;
            fork write_frame(); read_frame(); join
            @(negedge clk);
            if (!complete || accepted != WORDS || released != 17 || y_rows != 130560 ||
                uv_means != 16320 || concurrent_rw == 0 || waiting == 0)
                $fatal(1, "Missing frame coverage");
            if (test == 0 && boundaries !== {480{1'b1}})
                $fatal(1, "Missed a column reuse boundary");
            $display("PASS frame=%0d stripes=%0d Y_rows=%0d UV_means=%0d cycles=%0d concurrent=%0d blocked=%0d waits=%0d boundaries=%0d",
                     test, released, y_rows, uv_means, cycles, concurrent_rw, blocked, waiting, $countones(boundaries));
        end
        $finish;
    end
endmodule
