`timescale 1ns/1ps

module av1_prefenced_source_tb;
    localparam int WIDTH = 128, HEIGHT = 64, SPLIT = 64, STRIDE = 16384;
    localparam logic [63:0] BASE = 64'h84000000, SECOND_SOURCE = BASE + 3*STRIDE;
    logic clk = 0, reset = 1;
    always #2.5 clk = !clk;

    logic capture_open, pixel_ready;
    logic source_valid = 0, source_good, source_ready;
    logic [63:0] prepared_source_base;
    logic read_invalidate, write_flush, write_valid, write_ready;
    logic write_idle = 0, memory_error = 0;
    logic [63:0] write_address, source_base, reference_base, reconstruction_base;
    logic [31:0] write_word;
    logic block_valid, block_ready = 0, block_done = 0, block_done_ready;
    logic [10:0] block_x, block_y;
    logic recon_valid = 0, recon_ready, last_in_picture;
    logic [1:0] recon_plane;
    logic [10:0] recon_x, recon_y;
    logic encoded_valid = 0, encoded_ready;
    logic result_valid, result_good, result_ready = 0, reference_valid;
    int cycles = 0, invalidations = 0, total_writes = 0;

    av1_picture_store #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .TILE_SPLIT(SPLIT),
        .Y_PITCH(WIDTH), .C_PITCH(WIDTH/2), .BASE(BASE), .SLOT_STRIDE(STRIDE),
        .PREFENCED_SOURCE(1)) dut (
        .clk, .reset, .capture_open, .pixel_valid(1'b1), .pixel_ready,
        .pixel_plane(2'b0), .pixel_x(11'd0), .pixel_y(11'd0), .pixel_data(32'hffffffff),
        .source_valid, .source_good, .source_ready, .prepared_source_base,
        .block_valid, .block_ready, .block_x, .block_y, .block_rows(), .block_tile(),
        .first_in_tile(), .last_in_tile(), .last_in_picture, .above_available(), .left_available(),
        .block_done, .block_good(1'b1), .block_done_ready, .tile_available(2'b11), .abort_picture(1'b0),
        .reference_valid, .source_base, .reference_base, .reconstruction_base,
        .recon_valid, .recon_ready, .recon_plane, .recon_x, .recon_y, .recon_data(32'h87654321),
        .encoded_valid, .encoded_good(1'b1), .encoded_ready, .result_valid, .result_good, .result_ready,
        .write_valid, .write_flush, .read_invalidate, .write_ready, .write_idle, .memory_error,
        .write_address, .write_word
    );

    assign write_ready = cycles%4 != 0;
    always @(posedge clk) if (!reset) begin
        cycles <= cycles+1;
        if (capture_open || pixel_ready) $fatal(1,"In-band source intake was enabled");
        if (read_invalidate) invalidations <= invalidations+1;
        if (write_valid && write_ready) begin
            if (!recon_valid || write_word != 32'h87654321)
                $fatal(1,"Unexpected source write in prepared-source mode");
            if (write_address < reconstruction_base || write_address >= reconstruction_base+STRIDE)
                $fatal(1,"Reconstruction escaped its allocated bank");
            total_writes <= total_writes+1;
        end
    end

    task automatic prepare(input logic [63:0] frame_base, input bit good, fail_memory);
        int prior_invalidations;
        prior_invalidations = invalidations;
        write_idle = 0;
        prepared_source_base = frame_base;
        source_good = good;
        source_valid = 1;
        @(posedge clk);
        if (!source_ready) $fatal(1,"Prepared-source holdoff while idle");
        @(negedge clk);
        source_valid = 0;
        prepared_source_base = 64'hcafef00d;
        repeat (4) begin
            @(negedge clk);
            if (block_valid || result_valid || source_ready || read_invalidate ||
                !write_flush || source_base != frame_base)
                $fatal(1,"Prepared source changed or reached encode before the memory epoch fence");
        end
        memory_error = fail_memory;
        write_idle = 1;
        @(negedge clk);
        if (invalidations != prior_invalidations+1 || source_base != frame_base)
            $fatal(1,"Prepared source and read-invalidate did not advance together");
    endtask

    task automatic run_frame(input logic [63:0] frame_base, input bit expect_last);
        logic [63:0] old_reference, destination;
        int old_total;
        old_reference = reference_base;
        destination = reconstruction_base;
        old_total = total_writes;
        prepare(frame_base,1,0);
        for (int block_number=0; block_number<32; block_number++) begin
            int x, y;
            while (!block_valid) @(negedge clk);
            if (source_ready || source_base != frame_base || reference_valid != expect_last ||
                reference_base != old_reference || last_in_picture != (block_number == 31))
                $fatal(1,"Frame ownership changed mid-picture");
            x = int'(block_x);
            y = int'(block_y);
            block_ready = 1;
            @(negedge clk);
            block_ready = 0;
            for (int p=0; p<3; p++) begin
                int n;
                n = p == 0 ? 16 : 8;
                for (int row=0; row<n; row++)
                    for (int col=0; col<n; col+=4) begin
                        recon_valid = 1;
                        recon_plane = 2'(p);
                        recon_x = 11'((p == 0 ? x : x/2) + col);
                        recon_y = 11'((p == 0 ? y : y/2) + row);
                        do @(posedge clk); while (!recon_ready);
                        @(negedge clk);
                    end
                recon_valid = 0;
            end
            if (block_number == 31) write_idle = 0;
            block_done = 1;
            do @(posedge clk); while (!block_done_ready);
            @(negedge clk);
            block_done = 0;
        end
        repeat (3) begin
            @(negedge clk);
            if (!write_flush || encoded_ready || result_valid || reference_base != old_reference)
                $fatal(1,"LAST released before the reconstruction fence");
        end
        write_idle = 1;
        @(negedge clk);
        if (!encoded_ready || reference_base != old_reference)
            $fatal(1,"LAST released before packet commit");
        encoded_valid = 1;
        @(negedge clk);
        encoded_valid = 0;
        if (!result_valid || !result_good || !reference_valid || reference_base != destination ||
            source_base != frame_base || total_writes-old_total != WIDTH*HEIGHT*3/8)
            $fatal(1,"Prepared picture failed its reconstruction or packet commit");
        result_ready = 1;
        @(negedge clk);
        result_ready = 0;
    endtask

    task automatic reject_frame(input bit good, fail_memory);
        logic [63:0] old_reference;
        old_reference = reference_base;
        prepare(SECOND_SOURCE,good,fail_memory);
        if (!result_valid || result_good || block_valid || encoded_ready || reference_base != old_reference)
            $fatal(1,"Rejected prepared source changed reference or reached encode");
        result_ready = 1;
        memory_error = 0;
        @(negedge clk);
        result_ready = 0;
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        reject_frame(0,0);
        run_frame(BASE,0);
        reject_frame(1,1);
        run_frame(SECOND_SOURCE,1);
        prepare(BASE,1,0);
        if (!block_valid) $fatal(1,"Expected a prepared picture to be pending at reset");
        reset = 1;
        @(negedge clk);
        reset = 0;
        repeat (4) begin
            @(negedge clk);
            if (!source_ready || block_valid || read_invalidate || result_valid || reference_valid ||
                write_valid || encoded_ready)
                $fatal(1,"Prepared source or reference escaped an empty soft reset");
        end
        run_frame(BASE,0);
        $display("AV1_PREFENCED_SOURCE_PASS pictures=3 rejected=2 stable_source=1 reset_cancels_pending=1");
        $finish;
    end

    initial begin
        #1000000;
        $fatal(1,"Prepared source watchdog");
    end
endmodule
