`timescale 1ns/1ps
module ingress_tb;
    localparam int W = 16, H = 4, PADDED = 6;
    logic clk = 0, reset = 1;
    always #5 clk = !clk;
    logic word_valid = 0, word_sof = 0, word_eol = 0, camera_fault = 0;
    logic [31:0] word_data;
    logic [63:0] word_frame_id = 0, word_capture_ticks = 0;
    wire pixel_valid, source_valid, source_good, error;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;
    wire [31:0] pixel_data;
    wire [63:0] source_frame_id, source_capture_ticks;
    logic block_sink = 0, source_ready = 0;
    int ticks = 0;
    wire pixel_ready = !block_sink && ticks % 7 != 1;
    imx477_stream_ingress #(.WIDTH(W), .HEIGHT(H), .CODED_HEIGHT(PADDED),
                             .FIFO_AW(3), .TIMEOUT_CYCLES(256)) dut (.*);

    int samples [0:2];
    bit checking = 0;
    logic stalled;
    logic [55:0] held;
    always @(posedge clk) begin
        ticks <= ticks + 1;
        if (ticks > 4000) $fatal(1, "Timeout");
        if (reset || error) stalled <= 0;
        else begin
            if (stalled && (!pixel_valid || held !== {pixel_plane,pixel_x,pixel_y,pixel_data}))
                $fatal(1, "Pixel changed under backpressure");
            held <= {pixel_plane,pixel_x,pixel_y,pixel_data};
            stalled <= pixel_valid && !pixel_ready;
        end
        if (checking && pixel_valid && pixel_ready) begin
            int p, x, y, w;
            logic [7:0] expected;
            p = int'(pixel_plane);
            w = p != 0 ? W/2 : W;
            x = samples[p] % w;
            y = samples[p] / w;
            if (p > 2 || pixel_x !== 11'(x) || pixel_y !== 11'(y))
                $fatal(1, "Bad coordinate");
            for (int k=0; k<4; k++) begin
                if (y >= (p != 0 ? H/2 : H)) expected = 128;
                else if (p == 0) expected = 8'(y*W + x + k);
                else expected = 8'(80*p + y*2 + 1 + x + k);
                if (pixel_data[8*k+:8] !== expected)
                    $fatal(1, "Bad sample at plane %0d x=%0d y=%0d", p, x+k, y);
            end
            samples[p] += 4;
        end
    end

    task automatic send_pair(input int y, n);
        word_valid = 1;
        word_sof = y == 0 && n == 0;
        word_eol = n == W/2-1;
        word_data = {8'(160+y+n), 8'(W*y+2*n+1), 8'(80+y+n), 8'(W*y+2*n)};
        if (word_sof) begin
            word_frame_id++;
            word_capture_ticks = 100*word_frame_id;
        end
        @(negedge clk);
        word_valid = 0;
        word_sof = 0;
        word_eol = 0;
    endtask

    task automatic verdict(input bit good, input logic [63:0] frame_id);
        while (!source_valid) @(negedge clk);
        repeat (5) begin
            if (!source_valid || source_good !== good || error !== !good || pixel_valid ||
                source_frame_id !== frame_id || source_capture_ticks !== 100*frame_id)
                $fatal(1, "Bad result for frame %0d", frame_id);
            @(negedge clk);
        end
        source_ready = 1;
        @(negedge clk);
        source_ready = 0;
        if (source_valid) $fatal(1, "Result did not retire");
    endtask

    task automatic good_frame;
        checking = 1;
        for (int p=0;p<3;p++) samples[p]=0;
        for (int y=0;y<H;y++) begin
            for (int n=0;n<W/2;n++) begin
                send_pair(y,n);
                @(negedge clk);
            end
            repeat (6) @(negedge clk);
        end
        verdict(1, word_frame_id);
        if (samples[0] != W*PADDED || samples[1] != W*PADDED/4 || samples[2] != W*PADDED/4)
            $fatal(1, "Missing output");
        checking = 0;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        send_pair(1,1);  // Ignore partial input on startup.
        good_frame();
        good_frame();

        // A bad SOF must report an error even with no output pixels.
        camera_fault = 1;
        send_pair(0,0);
        camera_fault = 0;
        verdict(0, word_frame_id);

        send_pair(0,0);
        send_pair(0,7);  // Early EOL
        verdict(0, word_frame_id);
        send_pair(0,0);
        send_pair(0,0);  // Unexpected SOF
        verdict(0, word_frame_id-1);
        send_pair(0,0);  // Incomplete frame eventually times out.
        verdict(0, word_frame_id);

        block_sink = 1;
        for (int y=0;y<2;y++) for (int n=0;n<W/2;n++) send_pair(y,n);
        if (!error) $fatal(1, "Expected FIFO overrun");
        verdict(0, word_frame_id);
        block_sink = 0;
        good_frame();

        for (int n=0;n<W/2;n++) send_pair(0,n);
        reset = 1;
        repeat (2) @(negedge clk);
        reset = 0;
        good_frame();
        $display("IMX477_STREAM_INGRESS_PASS good=4 rejected=5 reset=1");
        $finish;
    end
endmodule
