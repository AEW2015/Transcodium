`timescale 1ns/1ps

module av1_block_recon_ddr_tb #(parameter int PLANE = 0, parameter bit PACKED_ROWS = 0);
    localparam int N = PLANE == 0 ? 16 : 8;
    localparam int RI = $clog2(N);
    localparam int PITCH_BYTES = 64, LUMA = 1920*1080, FRAME = LUMA*3/2;
    localparam int WIDTH = PLANE == 0 ? 1920 : 960;
    localparam int X = PLANE == 0 ? 928 : 464, Y = PLANE == 0 ? 512 : 256;
    localparam int OFFSET = PLANE == 0 ? 0 : LUMA + (PLANE-1)*LUMA/4;
    localparam logic [63:0] SOURCE = 64'h84000000, BANK_0 = 64'h84400000, BANK_1 = 64'h84800000;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;
    logic start_valid = 0, start_ready, inter;
    logic [63:0] source_address = SOURCE, reference_address, destination_address;
    logic [15:0] pitch = PITCH_BYTES;
    logic [RI:0] visible_rows = (RI+1)'(N);
    logic [7:0] dc_pixel = 128;
    logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac;
    logic read_valid, read_ready, response_valid, response_error = 0, response_ready;
    logic [63:0] read_address, accepted_address, write_address;
    logic [31:0] response_word, write_word;
    logic [127:0] response_source_pixels, response_reference_pixels;
    logic [3:0] write_col, write_row;
    logic write_valid, write_ready, level_valid, level_ready, result_valid, result_good;
    logic result_ready = 0;
    logic [RI-1:0] level_row;
    logic [18*N-1:0] level_values;
    logic [8*N-1:0] bottom_pixels, right_pixels;
    int tick = 0, frame, delay_left;
    int words, level_rows, reads;
    logic pending;
    logic [7:0] source_pixels[N*N], banks[2][N*N], expected_pixels[N*N];
    int native_levels[N*N];
    av1_block_recon_ddr #(.N(N), .PACKED_ROWS(PACKED_ROWS)) dut (.input_rows_done(), .*);

    assign read_ready = !reset && !pending && tick%4 != 0;
    assign response_valid = pending && delay_left == 0;
    assign write_ready = tick%5 != 1;
    assign level_ready = tick%3 == 2;
    always_comb begin
        int address_offset, index;
        address_offset = int'(accepted_address -
            (accepted_address >= BANK_1 ? BANK_1 : accepted_address >= BANK_0 ? BANK_0 : SOURCE));
        index = address_offset / PITCH_BYTES * N + address_offset % PITCH_BYTES;
        for (int lane=0; lane<4; lane++)
            response_word[8*lane+:8] = PACKED_ROWS ? 8'hce : accepted_address < BANK_0 ?
                source_pixels[index+lane] : banks[accepted_address >= BANK_1][index+lane];
        response_source_pixels = '0;
        response_reference_pixels = '0;
        for (int lane=0; lane<N; lane++) begin
            response_source_pixels[8*lane+:8] = source_pixels[index+lane];
            response_reference_pixels[8*lane+:8] = banks[reference_address == BANK_1][index+lane];
        end
    end
    always @(posedge clk) begin
        tick <= tick + 1;
        if (reset || start_valid && start_ready) begin
            pending <= 0;
            words <= 0;
            level_rows <= 0;
            reads <= 0;
        end else begin
            if (read_valid && read_ready) begin
                int word_number, base_offset;
                word_number = reads % (N/4);
                base_offset = PACKED_ROWS ? reads * PITCH_BYTES :
                    reads / ((inter ? 2 : 1)*(N/4)) * PITCH_BYTES + 4*word_number;
                if (read_address !== 64'(base_offset) + (!PACKED_ROWS && inter && ((reads/(N/4))%2) ?
                    reference_address : source_address))
                    $fatal(1,"Unexpected block read %h",read_address);
                reads <= reads + 1;
                accepted_address <= read_address;
                pending <= 1;
                delay_left <= tick%3 + 1;
            end else if (pending && delay_left > 0) delay_left <= delay_left - 1;
            else if (response_valid && response_ready) pending <= 0;
            if (write_valid) begin
                int row, col;
                row = words/(N/4);
                col = (words%(N/4))*4;
                if (write_address !== destination_address + 64'(row*PITCH_BYTES + col) ||
                    write_row != row || write_col != col)
                    $fatal(1,"Unexpected reconstruction address");
                for (int lane=0; lane<4; lane++) begin
                    if (write_word[8*lane+:8] !== expected_pixels[(col+lane)*N+row])
                        $fatal(1,"Reconstruction mismatch plane=%0d frame=%0d row=%0d col=%0d",
                               PLANE,frame,row,col+lane);
                    if (write_ready) banks[destination_address == BANK_1][row*N+col+lane] <= write_word[8*lane+:8];
                end
                if (write_ready) words <= words + 1;
            end
            if (level_valid) begin
                if (level_row != level_rows) $fatal(1,"Quant row ordering mismatch");
                for (int col=0; col<N; col++)
                    if ($signed(level_values[18*col+:18]) != native_levels[level_rows*N+col])
                        $fatal(1,"Quant mismatch plane=%0d frame=%0d row=%0d col=%0d",
                               PLANE,frame,level_rows,col);
                if (level_ready) level_rows <= level_rows + 1;
            end
        end
    end

    int factors, input_file, recon_file, level_file, value;
    string input_path;
    initial begin
        if (!$value$plusargs("input=%s",input_path)) $fatal(1,"Missing I420 source");
        factors = $fopen("quant.txt","r");
        input_file = $fopen(input_path,"rb");
        recon_file = $fopen($sformatf("expected-recon-%0d.bin",PLANE),"rb");
        level_file = $fopen($sformatf("expected-levels-%0d.txt",PLANE),"r");
        if (!factors || !input_file || !recon_file || !level_file ||
            $fscanf(factors,"%d %d %d %d %d %d",round_dc,round_ac,quant_dc,quant_ac,dequant_dc,dequant_ac) != 6)
            $fatal(1,"Cannot read block fixtures");
        repeat (5) @(negedge clk);
        reset = 0;
        @(negedge clk);
        for (frame=0; frame<3; frame++) begin
            for (int row=0; row<N; row++) begin
                if ($fseek(input_file,frame*FRAME+OFFSET+(Y+row)*WIDTH+X,0) != 0)
                    $fatal(1,"Cannot seek to picture block");
                for (int col=0; col<N; col++) begin
                    value = $fgetc(input_file);
                    if (value < 0) $fatal(1,"Short picture block");
                    source_pixels[row*N+col] = 8'(value);
                end
            end
            for (int i=0; i<N*N; i++) begin
                value = $fgetc(recon_file);
                if (value < 0 || $fscanf(level_file,"%d",native_levels[i]) != 1)
                    $fatal(1,"Short reconstruction oracle");
                expected_pixels[i] = 8'(value);
            end
            inter = frame != 0;
            destination_address = frame%2 ? BANK_1 : BANK_0;
            reference_address = frame%2 ? BANK_0 : BANK_1;
            if (!start_ready) $fatal(1,"Previous block did not retire");
            start_valid = 1;
            @(negedge clk);
            start_valid = 0;
            while (!result_valid) @(negedge clk);
            if (!result_good || words != N*N/4 || level_rows != N ||
                reads != (PACKED_ROWS ? N : N*N/4*(inter ? 2 : 1)))
                $fatal(1,"Incomplete block reconstruction transport");
            for (int i=0; i<N; i++)
                if (bottom_pixels[8*i+:8] !== expected_pixels[i*N+N-1] ||
                    right_pixels[8*i+:8] !== expected_pixels[(N-1)*N+i])
                    $fatal(1,"Reconstructed edge mismatch");
            result_ready = 1;
            @(negedge clk);
            result_ready = 0;
        end
        $display("AV1_BLOCK_RECON_DDR_PASS plane=%0d blocks=3",PLANE);
        if (PACKED_ROWS) $display("AV1_BLOCK_RECON_PACKED_ROWS_PASS plane=%0d blocks=3",PLANE);
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1,"Block reconstruction watchdog");
    end
endmodule
