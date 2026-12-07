`timescale 1ns/1ps

module prores_idct_passes_tb;
    localparam int ROWS = 64 * 8;
    logic clk = 0;
    logic reset;
    logic [1:0] in_valid, in_ready, out_valid, out_ready, out_last;
    logic [1:0][7:0][15:0] levels, weights;
    logic [1:0][7:0][9:0] pixels;
    logic [7:0][15:0] source_levels [ROWS];
    logic [7:0][15:0] source_weights [ROWS];
    logic [7:0][9:0] observed [2][ROWS];
    int input_row [2], output_row [2], last_cycle [2];
    int unsigned random_state = 32'h53101760;

    always #2.5 clk = !clk;
    for (genvar design_index = 0; design_index < 2; design_index++) begin : variants
        prores_idct8_interleaved #(.PARALLEL_PASSES(design_index == 1)) idct (
            .clk, .reset, .in_valid(in_valid[design_index]), .in_ready(in_ready[design_index]),
            .in_level(levels[design_index]), .in_weight(weights[design_index]),
            .out_valid(out_valid[design_index]), .out_ready(out_ready[design_index]),
            .out_pixel(pixels[design_index]), .out_last(out_last[design_index])
        );
    end

    function automatic int unsigned random_word();
        random_state ^= random_state << 13;
        random_state ^= random_state >> 17;
        random_state ^= random_state << 5;
        return random_state;
    endfunction

    task automatic compare_designs(input bit stalls);
        int cycle;
        logic [1:0] input_held;
        reset = 1;
        in_valid = '0;
        out_ready = '0;
        input_held = '0;
        for (int i = 0; i < 2; i++) begin
            input_row[i] = 0;
            output_row[i] = 0;
            last_cycle[i] = 0;
        end
        repeat (3) @(negedge clk);
        reset = 0;
        cycle = 0;
        while (output_row[0] < ROWS || output_row[1] < ROWS) begin
            cycle++;
            if (cycle > 8 * ROWS) $fatal(1, "IDCT drain timed out");
            for (int i = 0; i < 2; i++) begin
                in_valid[i] = input_row[i] < ROWS &&
                              (input_held[i] || !stalls || (random_word() % 5 != 0));
                out_ready[i] = !stalls || (cycle % 97 >= 13 && random_word() % 6 != 0);
                if (input_row[i] < ROWS) begin
                    levels[i] = source_levels[input_row[i]];
                    weights[i] = source_weights[input_row[i]];
                end
            end
            @(posedge clk);
            for (int i = 0; i < 2; i++) begin
                input_held[i] = in_valid[i] && !in_ready[i];
                if (in_valid[i] && in_ready[i]) input_row[i]++;
                if (out_valid[i] && out_ready[i]) begin
                    if (output_row[i] >= ROWS || out_last[i] != (output_row[i] % 8 == 7))
                        $fatal(1, "IDCT output row or block marker out of bounds");
                    observed[i][output_row[i]] = pixels[i];
                    output_row[i]++;
                    last_cycle[i] = cycle;
                end
            end
            @(negedge clk);
        end
        for (int row = 0; row < ROWS; row++) begin
            if (observed[0][row] !== observed[1][row])
                $fatal(1, "IDCT mismatch at output row %0d", row);
        end
        if (!stalls && last_cycle[1] * 3 > last_cycle[0] * 2)
            $fatal(1, "Parallel IDCT fell below 1.5x the shared vector rate");
        $display("PRORES_IDCT_PASSES_PASS stalls=%0d samples=%0d shared_cycles=%0d parallel_cycles=%0d",
                 stalls, ROWS * 8, last_cycle[0], last_cycle[1]);
    endtask

    initial begin
        for (int row = 0; row < ROWS; row++) begin
            for (int column = 0; column < 8; column++) begin
                source_levels[row][column] = 16'(int'(random_word() % 513) - 256);
                source_weights[row][column] = 16'(1 + random_word() % 1024);
            end
        end
        @(negedge clk);
        compare_designs(0);
        compare_designs(1);
        $finish;
    end
endmodule
