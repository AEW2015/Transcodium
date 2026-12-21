// H.264 8-bit 4:2:0 chroma prediction. Send one component per command.
module avc_uhd_chroma_intra_predict (
    input  logic        clk, reset,
    input  logic        in_valid,
    output logic        in_ready,
    input  logic [1:0]  mode,
    input  logic [1:0]  top_available, left_available,
    input  logic        corner_available,
    input  logic [63:0] top_edge, left_edge,
    input  logic [7:0]  corner,
    output logic        out_valid,
    input  logic        out_ready,
    output logic [63:0] pixels,
    output logic [2:0]  row_index,
    output logic        out_last, out_error
);
    typedef enum logic [1:0] {IDLE, PREPARE, EMIT} phase_t;
    typedef logic signed [19:0] plane_t;
    typedef logic [9:0] sum_t;
    phase_t phase;
    logic [1:0] saved_mode;
    logic [63:0] saved_top, saved_left;
    logic [7:0] dc00, dc01, dc10, dc11;
    plane_t horizontal, vertical, b, c, plane_b, plane_c, plane_row;

    assign in_ready = phase == IDLE && !reset;
    assign out_valid = phase == EMIT && !reset;
    assign out_last = out_valid && (out_error || row_index == 7);

    function automatic sum_t sum4(input logic [31:0] edge_samples);
        return sum_t'(edge_samples[7:0]) + sum_t'(edge_samples[15:8]) +
               sum_t'(edge_samples[23:16]) + sum_t'(edge_samples[31:24]);
    endfunction

    function automatic logic [7:0] dc(input sum_t above, left,
                                      input logic above_ok, left_ok);
        case ({above_ok, left_ok})
            2'b11: return 8'((11'(above) + 11'(left) + 11'd4) >> 3);
            2'b10: return 8'((above + 10'd2) >> 2);
            2'b01: return 8'((left + 10'd2) >> 2);
            default: return 128;
        endcase
    endfunction

    function automatic plane_t gradient(input logic [63:0] edge_samples, input logic [7:0] top_left);
        plane_t accum, delta;
        accum = 0;
        for (int i = 0; i < 3; i++) begin
            delta = plane_t'({1'b0, edge_samples[(4+i)*8+:8]}) - plane_t'({1'b0, edge_samples[(2-i)*8+:8]});
            accum += plane_t'(i + 1) * delta;
        end
        return accum + 20'sd4 * (plane_t'({1'b0, edge_samples[63:56]}) - plane_t'({1'b0, top_left}));
    endfunction

    function automatic logic [7:0] clip(input plane_t value);
        if (value < 0) return 0;
        if (value > 255) return 255;
        return value[7:0];
    endfunction

    wire sum_t top0 = sum4(top_edge[31:0]);
    wire sum_t top1 = sum4(top_edge[63:32]);
    wire sum_t left0 = sum4(left_edge[31:0]);
    wire sum_t left1 = sum4(left_edge[63:32]);
    assign b = (20'sd34 * horizontal + 20'sd32) >>> 6;
    assign c = (20'sd34 * vertical + 20'sd32) >>> 6;

    always_comb begin
        pixels = '0;
        if (!out_error) begin
            case (saved_mode)
                0: pixels = row_index[2] ? {{4{dc11}}, {4{dc10}}} : {{4{dc01}}, {4{dc00}}};
                1: pixels = {8{saved_left[row_index*8+:8]}};
                2: pixels = saved_top;
                3: for (int x = 0; x < 8; x++)
                    pixels[x*8+:8] = clip((plane_row + plane_b * plane_t'(x)) >>> 5);
            endcase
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
                    saved_top <= top_edge;
                    saved_left <= left_edge;
                    horizontal <= gradient(top_edge, corner);
                    vertical <= gradient(left_edge, corner);
                    dc00 <= dc(top0, left0, top_available[0], left_available[0]);
                    dc01 <= dc(top1, left0, top_available[1], !top_available[1] && left_available[0]);
                    dc10 <= dc(top0, left1, !left_available[1] && top_available[0], left_available[1]);
                    dc11 <= dc(top1, left1, top_available[1], left_available[1]);
                    out_error <= (mode == 1 && !(&left_available)) || (mode == 2 && !(&top_available)) ||
                                 (mode == 3 && !((&top_available) && (&left_available) && corner_available));
                    row_index <= 0;
                    phase <= PREPARE;
                end
                PREPARE: begin
                    plane_b <= b;
                    plane_c <= c;
                    plane_row <= 20'sd16 * (plane_t'({1'b0, saved_top[63:56]}) +
                                            plane_t'({1'b0, saved_left[63:56]})) + 20'sd16 - 20'sd3 * (b + c);
                    phase <= EMIT;
                end
                EMIT: if (out_ready) begin
                    if (out_last) phase <= IDLE;
                    else begin
                        row_index <= row_index + 1'b1;
                        plane_row <= plane_row + plane_c;
                    end
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
