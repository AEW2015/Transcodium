`timescale 1ns/1ps

// Model the block-addressed source storage at a fixed spatial location.
// The block's reference selection and feedback run inside the RTL engine.
module prores_reference_block_check #(
    parameter int PLANE = 0,
    parameter int N = 16
) (
    input logic clk, reset, pixel_fire,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic run_recon, discard_frame,
    output logic done = 0
);
    localparam int X = PLANE == 0 ? 928 : 464;
    localparam int Y = PLANE == 0 ? 512 : 256;
    localparam int INDEX_BITS = $clog2(N);
    logic [31:0] samples [N*N/4];
    logic [8*N-1:0] source_row, recon_pixels;
    logic source_valid = 0, source_ready, q_valid, recon_valid, block_done, has_reference;
    logic [INDEX_BITS-1:0] q_row, recon_column;
    logic [18*N-1:0] q_levels;
    logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac;
    logic coefficient_ready, coeff_done;
    logic token_valid, token_ready;
    logic [2:0] token_kind;
    logic [4:0] token_context;
    logic [3:0] token_symbol, token_max;
    logic start_tile = 0, finish_tile = 0, finish_ready, tile_done, tile_error;
    logic [12:0] read_address = 0;
    logic [7:0] read_data;
    logic [13:0] tile_bytes;
    int q_file, recon_file, factors_file;
    int input_words = 0, q_rows = 0, recon_columns = 0, blocks = 0, coefficient_blocks = 0;

    av1_last_block_recon #(.N(N)) dut (
        .clk, .reset, .source_valid, .source_ready, .source_row,
        .round_dc, .round_ac, .quant_dc, .quant_ac, .dequant_dc, .dequant_ac,
        .q_valid, .q_row, .q_levels, .recon_valid, .recon_column, .recon_pixels,
        .block_done, .has_reference
    );

    av1_dct_coeff_tokens #(.N(N)) syntax (
        .clk, .reset, .row_valid(q_valid), .row_ready(coefficient_ready), .row_levels(q_levels),
        .skip_context(4'd0), .dc_sign_context(2'd0), .tx_type_gap(), .tx_type_done(1'b1),
        .token_valid, .token_ready, .token_kind, .token_context, .token_symbol, .token_max,
        .block_done(coeff_done)
    );

    av1_residual_tile #(.CDF_FILE("coefficient-cdfs.hex"), .PACKED_ULTRARAM(1)) residual (
        .clk, .reset, .start_valid(start_tile), .start_ready(), .token_valid, .token_ready,
        .chroma(PLANE != 0), .token_kind, .token_context, .token_symbol, .token_max,
        .mode_valid(1'b0), .mode_ready(), .mode_address(10'd0), .mode_symbol(4'd0), .mode_max(4'd0),
        .finish(finish_tile), .finish_ready, .done(tile_done), .error(tile_error),
        .read_address, .read_data, .size(tile_bytes)
    );

    always @(posedge clk) if (!reset) begin
        if (tile_error) $fatal(1,"Residual coder rejected plane=%0d",PLANE);
        if (coeff_done) coefficient_blocks <= coefficient_blocks + 1;
        if (pixel_fire && pixel_plane == PLANE &&
            pixel_x >= X && pixel_x < X+N && pixel_y >= Y && pixel_y < Y+N) begin
            samples[(int'(pixel_y)-Y)*(N/4)+(int'(pixel_x)-X)/4] <= pixel_data;
            input_words <= input_words + 1;
        end
        if (run_recon) begin
            if (input_words != N*N/4) $fatal(1,"Missing source samples plane=%0d",PLANE);
            if (has_reference !== (blocks != 0)) $fatal(1,"Wrong reference selection plane=%0d",PLANE);
            input_words <= 0;
        end
        if (discard_frame) input_words <= 0;
        if (q_valid) begin
            if (int'(q_row) != q_rows || !coefficient_ready) $fatal(1,"Lost quant row");
            for (int i = 0; i < N; i++) $fdisplay(q_file,"%0d",$signed(q_levels[18*i+:18]));
            q_rows <= q_rows + 1;
        end
        if (recon_valid) begin
            if (int'(recon_column) != recon_columns) $fatal(1,"Bad reconstruction column");
            for (int i = 0; i < N; i++) $fwrite(recon_file,"%c",recon_pixels[8*i+:8]);
            recon_columns <= recon_columns + 1;
        end
        if (block_done) begin
            if (q_rows != N || recon_columns != N-1) $fatal(1,"Incomplete reconstructed block");
            $display("AV1_BLOCK_REFERENCE plane=%0d frame=%0d used_last=%b",PLANE,blocks,has_reference);
            blocks <= blocks + 1;
            q_rows <= 0;
            recon_columns <= 0;
        end
    end

    int fs_bytes, expected_byte;
    initial begin
        q_file = $fopen($sformatf("levels-%0d.txt",PLANE),"w");
        recon_file = $fopen($sformatf("recon-%0d.bin",PLANE),"wb");
        factors_file = $fopen("quant.txt","r");
        if (!q_file || !recon_file || !factors_file) $fatal(1,"Cannot open block vectors");
        if ($fscanf(factors_file,"%d %d %d %d %d %d",round_dc,round_ac,quant_dc,
                    quant_ac,dequant_dc,dequant_ac) != 6) $fatal(1,"Malformed quant factors");
        $fclose(factors_file);
        wait (!reset);
        @(negedge clk);
        start_tile = 1;
        @(negedge clk);
        start_tile = 0;
        for (int frame = 0; frame < 3; frame++) begin
            wait (run_recon);
            done = 0;
            @(negedge clk);
            for (int row = 0; row < N; row++) begin
                while (!source_ready) @(negedge clk);
                for (int word_index = 0; word_index < N/4; word_index++)
                    source_row[32*word_index+:32] = samples[row*(N/4)+word_index];
                source_valid = 1;
                @(negedge clk);
            end
            source_valid = 0;
            wait (blocks == frame + 1 && coefficient_blocks == frame + 1);
            if (frame != 2) done = 1;
            wait (!run_recon);
        end
        $fclose(q_file);
        $fclose(recon_file);
        @(negedge clk);
        while (!finish_ready) @(negedge clk);
        finish_tile = 1;
        @(negedge clk);
        finish_tile = 0;
        wait (tile_done);
        @(negedge clk);
        fs_bytes = $fopen($sformatf("expected-joined-residual-%0d.bin",PLANE),"rb");
        if (!fs_bytes || tile_bytes == 0) $fatal(1,"Missing joined residual reference");
        for (int i = 0; i < int'(tile_bytes); i++) begin
            read_address = 13'(i);
            @(negedge clk);
            expected_byte = $fgetc(fs_bytes);
            if (expected_byte < 0 || read_data !== 8'(expected_byte))
                $fatal(1,"Joined residual byte differs plane=%0d offset=%0d expected=%x actual=%x",
                       PLANE,i,expected_byte,read_data);
        end
        if ($fgetc(fs_bytes) >= 0) $fatal(1,"Truncated joined residual");
        $fclose(fs_bytes);
        $display("PRORES_JOINED_RESIDUAL plane=%0d blocks=%0d bytes=%0d",PLANE,blocks,tile_bytes);
        done = 1;
    end
endmodule
