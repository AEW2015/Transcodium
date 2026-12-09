`timescale 1ns/1ps

module scale_luma_q8_case #(
    parameter int LANES = 4
) (
    input logic clk,
    output logic done
);
    localparam int WIDTH = 32, HEIGHT = 24, OUTPUT_WIDTH = WIDTH / 2;
    localparam int ROW_BEATS = OUTPUT_WIDTH / LANES;
    localparam int HORIZONTAL_BEATS = HEIGHT * ROW_BEATS;
    localparam int RASTER_BEATS = HORIZONTAL_BEATS + HEIGHT / 2 * ROW_BEATS;
    localparam int BEATS = RASTER_BEATS + 256 + 8 + 2 + 1024;
    localparam int COEFFICIENTS [8] = '{-2, -11, 30, 111, 111, 30, -11, -2};

    logic rst, in_valid, in_ready, out_valid, out_ready;
    logic [LANES-1:0][7:0][7:0] in_samples;
    logic [LANES-1:0][7:0] out_pixels;

    scale_luma_q8_lanes #(.LANES(LANES)) dut (.*);

    function automatic int clamp_index(input int at, limit);
        if (at < 0) return 0;
        if (at >= limit) return limit - 1;
        return at;
    endfunction

    function automatic logic [7:0] picture(input int x, y);
        return 8'(39 * x + 67 * y + 9 * (x ^ y));
    endfunction

    function automatic logic [7:0] rounded_sample(input int total);
        if (total < -128) return 0;
        if (total >= 255 * 256 - 128) return 255;
        return 8'((total + 128) / 256);
    endfunction

    function automatic logic [7:0] horizontal(input int x, y);
        int total;
        total = 0;
        for (int tap = 0; tap < 8; ++tap)
            total += COEFFICIENTS[tap] * int'(picture(clamp_index(2 * x + tap - 3, WIDTH), y));
        return rounded_sample(total);
    endfunction

    function automatic logic [7:0] sample(input int ordinal, lane, tap);
        int x, y, direct;
        logic [31:0] mixed;
        if (ordinal < HORIZONTAL_BEATS) begin
            x = ordinal % ROW_BEATS * LANES + lane;
            y = ordinal / ROW_BEATS;
            return picture(clamp_index(2 * x + tap - 3, WIDTH), y);
        end
        if (ordinal < RASTER_BEATS) begin
            x = (ordinal - HORIZONTAL_BEATS) % ROW_BEATS * LANES + lane;
            y = (ordinal - HORIZONTAL_BEATS) / ROW_BEATS;
            return horizontal(x, clamp_index(2 * y + tap - 3, HEIGHT));
        end
        direct = ordinal - RASTER_BEATS;
        if (direct < 256) return 8'(direct);
        if (direct < 264) return tap == direct - 256 ? 8'hff : 8'h00;
        if (direct == 264) return COEFFICIENTS[tap] < 0 ? 8'hff : 8'h00;
        if (direct == 265) return COEFFICIENTS[tap] > 0 ? 8'hff : 8'h00;
        mixed = 32'(ordinal * 257 + lane * 13 + tap) * 32'h9e3779b9;
        return 8'((mixed ^ (mixed >> 16)) >> 7);
    endfunction

    function automatic int reference_total(input int ordinal, lane);
        int total;
        total = 0;
        for (int tap = 0; tap < 8; ++tap)
            total += COEFFICIENTS[tap] * int'(sample(ordinal, lane, tap));
        return total;
    endfunction

    initial begin : exercise
        int sent, retired, cycle, input_stalls, output_stalls, low_clamps, high_clamps, total;
        logic accepted, held;
        logic [LANES-1:0][7:0] held_pixels;

        rst = 1;
        in_valid = 0;
        out_ready = 0;
        in_samples = '1;
        done = 0;
        repeat (2) @(negedge clk);
        rst = 0;
        in_valid = 1;
        repeat (6) @(negedge clk);
        if (!out_valid || in_ready) $fatal(1, "the %0d-lane pipeline did not fill under backpressure", LANES);
        rst = 1;
        in_valid = 0;
        repeat (2) @(negedge clk);
        if (out_valid || in_ready) $fatal(1, "the %0d-lane reset did not clear the handshake", LANES);
        rst = 0;

        sent = 0;
        retired = 0;
        cycle = 0;
        accepted = 0;
        held = 0;
        input_stalls = 0;
        output_stalls = 0;
        low_clamps = 0;
        high_clamps = 0;
        while (retired < BEATS) begin
            if (cycle > BEATS * 4) $fatal(1, "the %0d-lane replay timed out", LANES);
            if (!in_valid || accepted) begin
                in_valid = sent < BEATS && (cycle % 9 != 4);
                if (in_valid)
                    for (int lane = 0; lane < LANES; ++lane)
                        for (int tap = 0; tap < 8; ++tap)
                            in_samples[lane][tap] = sample(sent, lane, tap);
            end
            out_ready = cycle % 31 < 18;
            @(posedge clk);
            accepted = in_valid && in_ready;
            if (accepted) sent++;
            if (in_valid && !in_ready) input_stalls++;
            if (held && (!out_valid || out_pixels !== held_pixels))
                $fatal(1, "the %0d-lane held output changed", LANES);
            held = out_valid && !out_ready;
            if (held) begin
                held_pixels = out_pixels;
                output_stalls++;
            end
            if (out_valid && out_ready) begin
                if (retired >= sent) $fatal(1, "the %0d-lane replay produced an unexpected beat", LANES);
                for (int lane = 0; lane < LANES; ++lane) begin
                    total = reference_total(retired, lane);
                    if (out_pixels[lane] !== rounded_sample(total))
                        $fatal(1, "lanes=%0d beat=%0d lane=%0d got=%0d expected=%0d",
                               LANES, retired, lane, out_pixels[lane], rounded_sample(total));
                    if (total < -128) low_clamps++;
                    if (total >= 256 * 256 - 128) high_clamps++;
                end
                retired++;
            end
            cycle++;
            @(negedge clk);
        end
        in_valid = 0;
        out_ready = 1;
        repeat (6) begin
            @(negedge clk);
            if (out_valid) $fatal(1, "the %0d-lane pipe duplicated a beat", LANES);
        end
        if (sent != retired || input_stalls == 0 || output_stalls == 0 || low_clamps == 0 || high_clamps == 0)
            $fatal(1, "the %0d-lane replay left coverage incomplete", LANES);
        $display("LUMA_Q8_PASS lanes=%0d beats=%0d outputs=%0d raster_outputs=%0d stalls_in=%0d stalls_out=%0d low=%0d high=%0d reset_full=1",
                 LANES, retired, retired * LANES, RASTER_BEATS * LANES, input_stalls, output_stalls, low_clamps, high_clamps);
        done = 1;
    end
endmodule

module scale_luma_q8_lanes_tb;
    logic clk = 0;
    logic done4, done8;
    always #5 clk = !clk;

    scale_luma_q8_case #(.LANES(4)) four (.clk(clk), .done(done4));
    scale_luma_q8_case #(.LANES(8)) eight (.clk(clk), .done(done8));

    initial begin
        wait (done4 && done8);
        $finish;
    end
endmodule
