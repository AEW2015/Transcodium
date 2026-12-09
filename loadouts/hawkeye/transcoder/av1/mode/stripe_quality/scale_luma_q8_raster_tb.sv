module scale_luma_q8_raster_case #(
    parameter int WIDTH = 32,
    parameter int HEIGHT = 24,
    parameter int FRAMES = 3,
    parameter int LANES = 4
) (
    input logic clk,
    output logic done
);
    localparam int INPUTS = WIDTH * HEIGHT * FRAMES;
    localparam int OUTPUTS = INPUTS / 4;
    localparam int FRAME_OUTPUTS = WIDTH * HEIGHT / 4;

    logic rst, in_valid, in_ready, out_valid, out_ready, out_last;
    logic [2*LANES-1:0][7:0] in_pixels;
    logic [LANES-1:0][7:0] out_pixels;
    logic [7:0] source [INPUTS];
    logic [7:0] expected [OUTPUTS];

    scale_luma_q8_raster #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .LANES(LANES)) dut (.*);

    initial begin : exercise
        string source_path, expected_path;
        int sent, retired, cycle, input_stalls, output_stalls, frame_markers;
        logic accepted, held, held_last;
        logic [LANES-1:0][7:0] held_pixels;

        if (!$value$plusargs("source=%s", source_path) || !$value$plusargs("expected=%s", expected_path))
            $fatal(1, "source and expected raster fixtures are required");
        $readmemh(source_path, source);
        $readmemh(expected_path, expected);
        rst = 1;
        in_valid = 0;
        out_ready = 0;
        in_pixels = '1;
        done = 0;
        repeat (2) @(negedge clk);
        rst = 0;
        in_valid = 1;
        for (int warm = 0; warm < WIDTH * HEIGHT * 2 && !(out_valid && !in_ready); ++warm)
            @(negedge clk);
        if (!out_valid || in_ready) $fatal(1, "raster reset precondition never reached");
        rst = 1;
        in_valid = 0;
        repeat (2) @(negedge clk);
        if (in_ready || out_valid || out_last) $fatal(1, "raster handshake stayed live in reset");
        rst = 0;

        sent = 0;
        retired = 0;
        cycle = 0;
        accepted = 0;
        held = 0;
        input_stalls = 0;
        output_stalls = 0;
        frame_markers = 0;
        while (retired < OUTPUTS) begin
            if (cycle > INPUTS * 4) $fatal(1, "raster replay timed out");
            if (!in_valid || accepted) begin
                in_valid = sent < INPUTS && (cycle % 13 < 10);
                if (in_valid)
                    for (int lane = 0; lane < 2*LANES; ++lane) in_pixels[lane] = source[sent + lane];
            end
            out_ready = cycle % 31 < 11;
            @(posedge clk);
            accepted = in_valid && in_ready;
            if (accepted) sent += 2*LANES;
            if (in_valid && !in_ready) input_stalls++;
            if (held && (!out_valid || out_pixels !== held_pixels || out_last !== held_last))
                $fatal(1, "held raster output changed");
            held = out_valid && !out_ready;
            if (held) begin
                held_pixels = out_pixels;
                held_last = out_last;
                output_stalls++;
            end
            if (out_valid && out_ready) begin
                for (int lane = 0; lane < LANES; ++lane)
                    if (out_pixels[lane] !== expected[retired + lane])
                        $fatal(1, "lanes=%0d pixel=%0d got=%0d expected=%0d", LANES,
                               retired + lane, out_pixels[lane], expected[retired + lane]);
                retired += LANES;
                if (out_last !== (retired % FRAME_OUTPUTS == 0)) $fatal(1, "frame-end marker moved");
                if (out_last) frame_markers++;
            end
            cycle++;
            @(negedge clk);
        end
        in_valid = 0;
        out_ready = 1;
        repeat (12) begin
            @(negedge clk);
            if (out_valid || out_last) $fatal(1, "unexpected extra raster output");
        end
        if (sent != INPUTS || frame_markers != FRAMES || input_stalls == 0 || output_stalls == 0)
            $fatal(1, "raster replay coverage incomplete");
        $display("LUMA_Q8_RASTER_PASS width=%0d height=%0d lanes=%0d frames=%0d outputs=%0d stalls_in=%0d stalls_out=%0d reset_full=1",
                 WIDTH, HEIGHT, LANES, frame_markers, retired, input_stalls, output_stalls);
        done = 1;
    end
endmodule

module scale_luma_q8_raster_tb #(
    parameter int WIDTH = 32,
    parameter int HEIGHT = 24
);
    logic clk = 0;
    logic done4, done8;
    always #5 clk = !clk;
    scale_luma_q8_raster_case #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .LANES(4)) four (.clk, .done(done4));
    scale_luma_q8_raster_case #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .LANES(8)) eight (.clk, .done(done8));

    initial begin
        wait (done4 && done8);
        $finish;
    end
endmodule
