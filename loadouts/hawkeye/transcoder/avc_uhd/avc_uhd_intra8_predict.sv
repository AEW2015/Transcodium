// H.264 Intra_8x8 luma including the reference-sample filter.
// Availability covers the complete left, top, and optional top-right edges.
module avc_uhd_intra8_predict (
    input  logic         clk, reset,
    input  logic         in_valid,
    output logic         in_ready,
    input  logic [3:0]   mode,
    input  logic         top_available, top_right_available, left_available, corner_available,
    input  logic [127:0] top_edge,
    input  logic [63:0]  left_edge,
    input  logic [7:0]   corner,
    output logic         out_valid,
    input  logic         out_ready,
    output logic [63:0]  pixels,
    output logic [2:0]   row_index,
    output logic         out_last, out_error
);
    typedef enum logic [1:0] {IDLE, PREPARE, EMIT} phase_t;
    phase_t phase;
    logic [3:0] saved_mode;
    logic saved_top_available, saved_left_available;
    logic [127:0] top, extended_top;
    logic [63:0] left;
    logic [7:0] top_left, dc;
    logic [10:0] top_sum, left_sum;

    function automatic logic [7:0] average2(input logic [7:0] a, b);
        return 8'((9'(a) + 9'(b) + 9'd1) >> 1);
    endfunction

    function automatic logic [7:0] average3(input logic [7:0] a, b, c);
        return 8'((10'(a) + 10'(b) * 10'd2 + 10'(c) + 10'd2) >> 2);
    endfunction

    function automatic logic [7:0] diagonal_sample(input logic [127:0] horizontal,
                                                    input logic [63:0] vertical,
                                                    input logic [7:0] top_left_pixel,
                                                    input int position);
        if (position > 0) return horizontal[(position-1)*8+:8];
        if (position < 0) return vertical[(-position-1)*8+:8];
        return top_left_pixel;
    endfunction

    function automatic logic [7:0] toward_corner(input logic [127:0] horizontal,
                                                  input logic [63:0] vertical,
                                                  input logic [7:0] top_left_pixel,
                                                  input int projection);
        int center;
        if (projection >= 0) begin
            center = (projection + 1) / 2;
            if (projection[0])
                return average3(diagonal_sample(horizontal, vertical, top_left_pixel, center-1),
                                diagonal_sample(horizontal, vertical, top_left_pixel, center),
                                diagonal_sample(horizontal, vertical, top_left_pixel, center+1));
            return average2(diagonal_sample(horizontal, vertical, top_left_pixel, center),
                            diagonal_sample(horizontal, vertical, top_left_pixel, center+1));
        end
        center = projection + 1;
        return average3(diagonal_sample(horizontal, vertical, top_left_pixel, center-1),
                        diagonal_sample(horizontal, vertical, top_left_pixel, center),
                        diagonal_sample(horizontal, vertical, top_left_pixel, center+1));
    endfunction

    function automatic logic [7:0] edge_pixel(input logic [127:0] edge_samples,
                                              input int last, position);
        return edge_samples[(position > last ? last : position)*8+:8];
    endfunction

    assign in_ready = !reset && phase == IDLE;
    assign out_valid = !reset && phase == EMIT;
    assign out_last = out_valid && (row_index == 7 || out_error);
    assign extended_top = top_right_available ? top_edge : {{8{top_edge[63:56]}}, top_edge[63:0]};

    always_comb begin
        top_sum = 0;
        left_sum = 0;
        for (int x = 0; x < 8; x++) begin
            top_sum += 11'(top[x*8+:8]);
            left_sum += 11'(left[x*8+:8]);
        end
    end

    always_comb begin
        int y, pos;
        y = int'(row_index);
        pixels = '0;
        for (int x = 0; x < 8; x++) begin
            pos = 0;
            if (!out_error) begin
                case (saved_mode)
                    0: pixels[x*8+:8] = top[x*8+:8];
                    1: pixels[x*8+:8] = left[y*8+:8];
                    2: pixels[x*8+:8] = dc;
                    3: pixels[x*8+:8] = average3(edge_pixel(top, 15, x+y), edge_pixel(top, 15, x+y+1),
                                                edge_pixel(top, 15, x+y+2));
                    4: pixels[x*8+:8] = average3(diagonal_sample(top, left, top_left, x-y-1),
                                                diagonal_sample(top, left, top_left, x-y),
                                                diagonal_sample(top, left, top_left, x-y+1));
                    5: pixels[x*8+:8] = toward_corner(top, left, top_left, 2*x-y);
                    6: pixels[x*8+:8] = toward_corner({64'b0, left}, top[63:0], top_left, 2*y-x);
                    7: begin
                        pos = x + y/2;
                        pixels[x*8+:8] = y[0] ? average3(top[pos*8+:8], top[(pos+1)*8+:8], top[(pos+2)*8+:8]) :
                                                average2(top[pos*8+:8], top[(pos+1)*8+:8]);
                    end
                    8: begin
                        pos = y + x/2;
                        pixels[x*8+:8] = x[0] ? average3(edge_pixel({64'b0, left}, 7, pos),
                                                        edge_pixel({64'b0, left}, 7, pos+1),
                                                        edge_pixel({64'b0, left}, 7, pos+2)) :
                                                average2(edge_pixel({64'b0, left}, 7, pos), edge_pixel({64'b0, left}, 7, pos+1));
                    end
                    default: ;
                endcase
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            row_index <= 0;
            out_error <= 0;
        end else begin
            case (phase)
                IDLE: if (in_valid) begin
                    saved_mode <= mode;
                    saved_top_available <= top_available;
                    saved_left_available <= left_available;
                    top[7:0] <= average3(corner_available ? corner : extended_top[7:0], extended_top[7:0], extended_top[15:8]);
                    for (int x = 1; x < 15; x++)
                        top[x*8+:8] <= average3(extended_top[(x-1)*8+:8], extended_top[x*8+:8], extended_top[(x+1)*8+:8]);
                    top[127:120] <= average3(extended_top[119:112], extended_top[127:120], extended_top[127:120]);
                    left[7:0] <= average3(corner_available ? corner : left_edge[7:0], left_edge[7:0], left_edge[15:8]);
                    for (int y = 1; y < 7; y++)
                        left[y*8+:8] <= average3(left_edge[(y-1)*8+:8], left_edge[y*8+:8], left_edge[(y+1)*8+:8]);
                    left[63:56] <= average3(left_edge[55:48], left_edge[63:56], left_edge[63:56]);
                    top_left <= average3(left_available ? left_edge[7:0] : corner, corner,
                                         top_available ? top_edge[7:0] : corner);
                    out_error <= mode > 8 || ((mode == 0 || mode == 3 || mode == 7) && !top_available) ||
                                 ((mode == 1 || mode == 8) && !left_available) ||
                                 ((mode >= 4 && mode <= 6) && !(top_available && left_available && corner_available));
                    row_index <= 0;
                    phase <= PREPARE;
                end
                PREPARE: begin
                    case ({saved_top_available, saved_left_available})
                        2'b11: dc <= 8'((12'(top_sum) + 12'(left_sum) + 12'd8) >> 4);
                        2'b10: dc <= 8'((top_sum + 11'd4) >> 3);
                        2'b01: dc <= 8'((left_sum + 11'd4) >> 3);
                        default: dc <= 128;
                    endcase
                    phase <= EMIT;
                end
                EMIT: if (out_ready) begin
                    if (out_last) phase <= IDLE;
                    else row_index <= row_index + 1'b1;
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
