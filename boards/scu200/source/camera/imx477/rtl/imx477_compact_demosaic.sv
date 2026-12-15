`timescale 1ns/1ps

// Bilinear RGGB to two 12-bit RGB pixels per clock. Input is cropped and
// black-corrected. Each valid pair starts at an even column, low pixel first.
// SOF and EOL mark the first and last accepted pairs. No output stalls.
module imx477_compact_demosaic #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080
) (
    input logic clk, reset,
    input logic valid, sof, eol,
    input logic [23:0] raw,
    output logic rgb_valid, rgb_sof, rgb_eol,
    output logic [71:0] rgb
);
    localparam int PAIRS = WIDTH / 2;
    localparam int X_BITS = $clog2(PAIRS);
    localparam int Y_BITS = $clog2(HEIGHT);
    initial begin
        if (WIDTH < 4 || WIDTH % 2 || HEIGHT < 2 || HEIGHT % 2)
            $fatal(1, "Expected even RGGB dimensions of at least 4x2");
    end

    logic active, draining;
    logic [X_BITS-1:0] next_x, drain_x;
    logic [Y_BITS-1:0] next_y;
    wire [X_BITS-1:0] x = sof ? '0 : next_x;
    wire [Y_BITS-1:0] y = sof ? '0 : next_y;
    wire accept = valid && (active || sof);
    wire last_row = y == Y_BITS'(HEIGHT-1);
    wire read_pair = draining || (accept && y != 0);
    wire [X_BITS-1:0] read_x = draining ? drain_x : x;

    // While receiving row y, interpolate row y-1. At EOF mirror the penultimate
    // row below the final row. The drain advances every clock, so even a new
    // frame arriving immediately can only overwrite a pair AFTER its read.
    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            draining <= 0;
            next_x <= 0;
            next_y <= 0;
            drain_x <= 0;
        end else begin
            if (draining) begin
                if (drain_x == X_BITS'(PAIRS-1)) draining <= 0;
                drain_x <= drain_x + 1'b1;
            end
            if (accept) begin
                active <= !(eol && last_row);
                next_x <= eol ? '0 : x + 1'b1;
                next_y <= eol ? y + 1'b1 : y;
                if (eol && last_row) begin
                    drain_x <= 0;
                    draining <= 1;
                end
            end
        end
    end

    // Two true lines of storage. Delay the write by one clock to avoid relying
    // on a particular primitive's read-during-write mode. No RAM reset needed.
    (* ram_style = "block" *) logic [23:0] even_line [0:PAIRS-1];
    (* ram_style = "block" *) logic [23:0] odd_line [0:PAIRS-1];
    logic [X_BITS-1:0] write_x;
    logic [23:0] even_q, odd_q, input_q;
    logic write_even, write_odd;
    logic read_q, first_q, last_q, top_q, bottom_q, odd_row_q;

    always_ff @(posedge clk) begin
        if (write_even) even_line[write_x] <= input_q;
        if (write_odd) odd_line[write_x] <= input_q;
        if (read_pair) begin
            even_q <= even_line[read_x];
            odd_q <= odd_line[read_x];
        end
        write_even <= !reset && accept && !y[0];
        write_odd <= !reset && accept && y[0];
        write_x <= x;
        input_q <= raw;
        read_q <= !reset && read_pair;
        first_q <= read_x == 0;
        last_q <= read_x == X_BITS'(PAIRS-1);
        top_q <= !draining && y == 1;
        bottom_q <= draining;
        odd_row_q <= draining || !y[0];
    end

    // Reflect edges about the nearest pixel to preserve Bayer phase.
    wire [23:0] center = odd_row_q ? odd_q : even_q;
    wire [23:0] older = odd_row_q ? even_q : odd_q;
    wire [23:0] above = top_q ? input_q : older;
    wire [23:0] below = bottom_q ? older : input_q;

    // Vertical sums are sufficient for all four bilinear interpolants.
    logic [12:0] vertical0, vertical1;
    logic [11:0] pixel0, pixel1;
    logic pair_valid, pair_first, pair_last, pair_top, pair_odd;
    always_ff @(posedge clk) begin
        pair_valid <= !reset && read_q;
        {pair_first,pair_last,pair_top,pair_odd} <= {first_q,last_q,top_q,odd_row_q};
        {pixel1,pixel0} <= center;
        vertical0 <= {1'b0,above[11:0]} + {1'b0,below[11:0]};
        vertical1 <= {1'b0,above[23:12]} + {1'b0,below[23:12]};
    end

    // Wait for the next pair to supply the right neighbour, except on the
    // last pair where we can reflect immediately even if blanking has begun.
    logic [11:0] left, c0, c1;
    logic [12:0] v_left, v0, v1;
    logic row_odd, start_frame, end_line;
    wire [11:0] right = end_line ? c0 : pixel0;
    wire [12:0] v_right = end_line ? v0 : vertical0;
    wire [12:0] h0 = {1'b0,left} + {1'b0,c1};
    wire [12:0] h1 = {1'b0,c0} + {1'b0,right};

    function automatic [11:0] mean2(input [12:0] sum);
        logic [12:0] rounded;
        rounded = sum + 13'd1;
        return rounded[12:1];
    endfunction

    function automatic [11:0] mean4(input [12:0] a, b);
        logic [13:0] rounded;
        rounded = {1'b0,a} + {1'b0,b} + 14'd2;
        return rounded[13:2];
    endfunction

    always_ff @(posedge clk) begin
        if (pair_valid) begin
            left <= pair_first ? pixel1 : c1;
            v_left <= pair_first ? vertical1 : v1;
            {c0,c1,v0,v1} <= {pixel0,pixel1,vertical0,vertical1};
            row_odd <= pair_odd;
        end
        end_line <= !reset && pair_valid && pair_last;
        if (reset) start_frame <= 0;
        else if (pair_valid) start_frame <= pair_top && pair_first;

        rgb_valid <= !reset && (end_line || (pair_valid && !pair_first));
        rgb_sof <= !reset && pair_valid && !pair_first && start_frame;
        rgb_eol <= !reset && end_line;
        // rgb_yuyv expects {R1,B1,G1,R0,B0,G0}.
        if (row_odd)
            rgb <= {mean4(v0,v_right), c1, mean4(h1,v1), mean2(v0), mean2(h0), c0};
        else
            rgb <= {mean2(h1), mean2(v1), c1, c0, mean4(v_left,v1), mean4(h0,v0)};
    end
endmodule
