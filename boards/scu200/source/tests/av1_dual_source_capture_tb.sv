`timescale 1ns/1ps

module av1_dual_source_capture_tb;
    localparam logic [63:0] SOURCE_0 = 64'h84000000;
    localparam logic [63:0] SOURCE_1 = 64'h84c00000;
    localparam int WORDS = 1920 * 1088 * 3 / 8;

    logic clk = 0;
    always #5 clk = ~clk;
    logic reset = 1, pixel_valid = 0, pixel_ready;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;
    logic frame_valid = 0, frame_good = 0, capture_open, frame_ready;
    logic prepared_valid, prepared_good, prepared_ready = 0;
    logic [63:0] prepared_base;
    logic result_valid = 0, result_good = 0;
    logic write_valid, write_flush, write_ready = 1, write_idle = 0, memory_error = 0;
    logic [63:0] write_address;
    logic [31:0] write_word;
    int writes = 0;

    av1_dual_source_capture dut (
        .frame_id(64'd0), .frame_capture_ticks(64'd0),
        .prepared_slot(), .prepared_frame_id(), .picture_frame_id(), .picture_capture_ticks(),
        .raw_release_valid(1'b0), .raw_release_slot(1'b0), .raw_release_good(1'b0),
        .raw_release_frame_id(64'd0), .raw_release_ready(), .raw_lease_error(), .*
    );

    always @(posedge clk)
        if (write_valid && write_ready) writes <= writes + 1;

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic restart;
        reset = 1;
        frame_valid = 0;
        result_valid = 0;
        pixel_valid = 0;
        prepared_ready = 0;
        memory_error = 0;
        write_idle = 0;
        tick();
        reset = 0;
        tick();
        if (!capture_open || prepared_valid || write_flush || prepared_base !== SOURCE_0)
            $fatal(1,"Reset failed to restore empty source slots");
    endtask

    task automatic present_word(input int plane, x, y);
        pixel_valid = 1;
        pixel_plane = 2'(plane);
        pixel_x = 11'(x);
        pixel_y = 11'(y);
        pixel_data = 32'((plane << 22) | (y << 11) | x);
        #1;
    endtask

    task automatic send_word(input logic [63:0] base, input int plane, x, y);
        logic [63:0] expected;
        expected = base + 64'(x) + 64'(y * (plane == 0 ? 2048 : 1024));
        if (plane > 0) expected += 64'(2048*1088 + (plane-1)*1024*544);
        present_word(plane,x,y);
        if (!capture_open || !pixel_ready || !write_valid || frame_ready ||
            write_address !== expected || write_word !== pixel_data)
            $fatal(1,"Bad write at plane=%0d x=%0d y=%0d base=%h",plane,x,y,base);
        tick();
        pixel_valid = 0;
    endtask

    task automatic reject_word(input int plane, x, y);
        present_word(plane,x,y);
        if (!capture_open || !pixel_ready || write_valid)
            $fatal(1,"Invalid coordinate or excess word reached DDR");
        tick();
        pixel_valid = 0;
    endtask

    task automatic picture(input logic [63:0] base);
        int first_write;
        first_write = writes;
        for (int plane = 0; plane < 3; plane++)
            for (int y = 0; y < (plane == 0 ? 1088 : 544); y++)
                for (int x = 0; x < (plane == 0 ? 1920 : 960); x += 4)
                    send_word(base,plane,x,y);
        if (writes-first_write != WORDS)
            $fatal(1,"Incomplete captured picture, made %0d writes",writes-first_write);
    endtask

    task automatic close_picture(input bit good);
        frame_valid = 1;
        frame_good = good;
        #1;
        if (!frame_ready) $fatal(1,"Frame should close after its last pixel");
        tick();
        frame_valid = 0;
        repeat (4) begin
            if (!write_flush || prepared_valid || capture_open)
                $fatal(1,"Frame was offered before its write fence");
            tick();
        end
        write_idle = 1;
        tick();
        write_idle = 0;
    endtask

    task automatic accept_picture(input logic [63:0] base, input bit good);
        repeat (4) begin
            if (!prepared_valid || prepared_good !== good || prepared_base !== base || capture_open)
                $fatal(1,"Bad or unstable prepared descriptor for base %h",base);
            tick();
        end
        prepared_ready = 1;
        tick();
        prepared_ready = 0;
        if (prepared_valid || capture_open != good)
            $fatal(1,"Descriptor acceptance failed to transfer its slot");
    endtask

    task automatic retire(input bit good);
        result_valid = 1;
        result_good = good;
        tick();
        result_valid = 0;
        #1;
    endtask

    initial begin
        restart();
        write_ready = 0;
        present_word(0,0,0);
        repeat (4) begin
            if (!write_valid || pixel_ready || write_address !== SOURCE_0 || write_word !== pixel_data)
                $fatal(1,"Backpressure changed the offered write");
            tick();
        end
        pixel_valid = 0;
        write_ready = 1;
        picture(SOURCE_0);
        close_picture(1);
        accept_picture(SOURCE_0,1);

        picture(SOURCE_1);
        close_picture(1);
        prepared_ready = 1;
        repeat (4) begin
            if (prepared_valid || capture_open)
                $fatal(1,"Reused a source slot while the encoder owned it");
            tick();
        end
        prepared_ready = 0;
        retire(1);
        accept_picture(SOURCE_1,1);

        picture(SOURCE_0);
        close_picture(1);
        retire(1);
        accept_picture(SOURCE_0,1);
        send_word(SOURCE_1,0,0,0);
        retire(0);
        if (capture_open || prepared_valid || !write_flush)
            $fatal(1,"An unsuccessful encode did not fail-stop capture");

        restart();
        send_word(SOURCE_0,0,0,0);
        reject_word(0,1920,0);
        reject_word(1,0,544);
        reject_word(2,1,0);
        reject_word(3,0,0);
        close_picture(1);
        accept_picture(SOURCE_0,0);
        retire(0);
        if (capture_open || prepared_valid) $fatal(1,"Malformed capture leaked another job");

        restart();
        picture(SOURCE_0);
        memory_error = 1;
        close_picture(1);
        accept_picture(SOURCE_0,0);

        restart();
        picture(SOURCE_0);
        reject_word(0,0,0);
        close_picture(1);
        accept_picture(SOURCE_0,0);

        restart();
        close_picture(0);
        accept_picture(SOURCE_0,0);
        restart();
        send_word(SOURCE_0,0,0,0);
        frame_good = 0;
        frame_valid = 1;
        tick();
        if (!write_flush || prepared_valid) $fatal(1,"Invalid frame did not enter flush");
        restart();
        $display("AV1_DUAL_SOURCE_CAPTURE_PASS writes=%0d",writes);
        $finish;
    end

    initial begin
        #50000000;
        $fatal(1,"Timed out exercising dual source capture");
    end
endmodule
