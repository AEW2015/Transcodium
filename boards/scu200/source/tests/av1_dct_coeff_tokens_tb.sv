`timescale 1ns/1ps

module av1_dct_coeff_tokens_check #(
    parameter int PLANE = 0,
    parameter int N = 16
) (output logic complete = 0);
    logic clk = 0, reset = 1;
    always #2.5 clk = ~clk;
    logic row_valid = 0, row_ready;
    logic [18*N-1:0] row_levels;
    logic [3:0] skip_context;
    logic [1:0] dc_sign_context;
    logic tx_type_gap, tx_type_done;
    logic token_valid, token_ready;
    logic [2:0] token_kind;
    logic [4:0] token_context;
    logic [3:0] token_symbol, token_max;
    logic block_done;
    logic start_tile = 0, tile_start_ready, tile_ready, finish_tile = 0, finish_ready, tile_done, tile_error;
    logic [12:0] read_address = 0;
    logic [7:0] read_data;
    logic [13:0] tile_bytes;
    int cycles = 0, blocks = 0, tokens = 0, max_block_cycles = 0, block_start;
    logic last_stall = 0;
    logic [15:0] last_token;
    int fs_input, fs_expected;
    av1_dct_coeff_tokens #(.N(N)) dut (.*);
    wire allow_token = cycles % 19 >= 4;
    assign token_ready = allow_token && tile_ready;
    assign tx_type_done = cycles % 7 == 0;
    av1_residual_tile #(.CDF_FILE("coefficient-cdfs.hex"), .PACKED_ULTRARAM(1)) residual (
        .clk, .reset, .start_valid(start_tile), .start_ready(tile_start_ready),
        .token_valid(token_valid && allow_token), .token_ready(tile_ready), .chroma(PLANE != 0),
        .token_kind, .token_context, .token_symbol, .token_max,
        .mode_valid(1'b0), .mode_ready(), .mode_address(10'd0), .mode_symbol(4'd0), .mode_max(4'd0),
        .finish(finish_tile), .finish_ready,
        .done(tile_done), .error(tile_error), .read_address, .read_data, .size(tile_bytes)
    );

    always @(posedge clk) if (!reset) begin
        cycles <= cycles + 1;
        if (tile_error) $fatal(1,"Adaptive residual tile error");
        if (last_stall &&
            (!token_valid || {token_kind,token_context,token_symbol,token_max} !== last_token))
            $fatal(1,"Unstable coefficient token");
        last_stall <= token_valid && !token_ready;
        last_token <= {token_kind,token_context,token_symbol,token_max};
        if (token_valid && token_ready) begin
            int kind, ctx, symbol, maximum;
            if ($fscanf(fs_expected,"%d %d %d %d",kind,ctx,symbol,maximum) != 4 ||
                kind != token_kind || ctx != token_context || symbol != token_symbol || maximum != token_max)
                $fatal(1,
                    "Token mismatch plane=%0d block=%0d token=%0d expected=%0d,%0d,%0d,%0d actual=%0d,%0d,%0d,%0d",
                    PLANE,blocks,tokens,kind,ctx,symbol,maximum,token_kind,token_context,token_symbol,token_max);
            tokens <= tokens + 1;
        end
        if (block_done) begin
            int kind, ctx, symbol, maximum;
            if ($fscanf(fs_expected,"%d %d %d %d",kind,ctx,symbol,maximum) != 4 || kind != -1)
                $fatal(1,"Missing coefficient token before block completion");
            blocks <= blocks + 1;
            if (cycles - block_start > max_block_cycles) max_block_cycles <= cycles - block_start;
        end
    end

    string fixture;
    int fs_bytes, expected_byte;
    initial begin
        if (!$value$plusargs("ref=%s",fixture)) $fatal(1,"Missing token fixture");
        fs_input = $fopen($sformatf("%s/token-input-%0d.txt",fixture,PLANE),"r");
        fs_expected = $fopen($sformatf("%s/expected-tokens-%0d.txt",fixture,PLANE),"r");
        if (!fs_input || !fs_expected) $fatal(1,"Cannot open coefficient token vectors");
        repeat (3) @(negedge clk);
        reset = 0;
        @(negedge clk);
        if (!tile_start_ready) $fatal(1,"Adaptive residual tile did not reset");
        start_tile = 1;
        @(negedge clk);
        start_tile = 0;
        for (int block_index = 0; block_index < 5; block_index++) begin
            skip_context = 4'(block_index % 4);
            dc_sign_context = 2'(block_index % 3);
            block_start = cycles;
            for (int row = 0; row < N; row++) begin
                while (!row_ready) @(negedge clk);
                for (int col = 0; col < N; col++) begin
                    int value;
                    if ($fscanf(fs_input,"%d",value) != 1) $fatal(1,"Missing quantized coefficient");
                    row_levels[18*col+:18] = 18'(value);
                end
                row_valid = 1;
                @(negedge clk);
            end
            row_valid = 0;
            wait (blocks == block_index + 1);
            @(negedge clk);
        end
        $fclose(fs_input);
        $fclose(fs_expected);
        while (!finish_ready) @(negedge clk);
        finish_tile = 1;
        @(negedge clk);
        finish_tile = 0;
        wait (tile_done);
        @(negedge clk);
        fs_bytes = $fopen($sformatf("%s/expected-residual-%0d.bin",fixture,PLANE),"rb");
        if (!fs_bytes || tile_bytes == 0) $fatal(1,"Missing adaptive residual reference");
        for (int i = 0; i < int'(tile_bytes); i++) begin
            read_address = 13'(i);
            @(negedge clk);
            expected_byte = $fgetc(fs_bytes);
            if (expected_byte < 0 || read_data !== 8'(expected_byte))
                $fatal(1,"Adaptive residual byte differs plane=%0d offset=%0d expected=%x actual=%x",
                       PLANE,i,expected_byte,read_data);
        end
        if ($fgetc(fs_bytes) >= 0) $fatal(1,"Truncated adaptive residual");
        $fclose(fs_bytes);
        complete = 1;
        $display("AV1_COEFF_TOKENS plane=%0d blocks=%0d tokens=%0d bytes=%0d max_cycles=%0d",
                 PLANE,blocks,tokens,tile_bytes,max_block_cycles);
    end
endmodule

module av1_dct_coeff_tokens_tb;
    wire [2:0] complete;
    for (genvar plane = 0; plane < 3; plane++) begin : planes
        av1_dct_coeff_tokens_check #(.PLANE(plane),.N(plane == 0 ? 16 : 8)) check_plane (complete[plane]);
    end
    initial begin
        wait (&complete);
        $display("AV1_COEFF_TOKENS_PASS");
        $finish;
    end
    initial #100000 $fatal(1,"Coefficient token simulation watchdog");
endmodule
