// H.264 8-bit Intra_16x16 luma prediction, one row per output transfer.
module avc_uhd_intra16_predict (
    input  logic         clk, reset,
    input  logic         in_valid,
    output logic         in_ready,
    input  logic [1:0]   mode,
    input  logic         top_available, left_available, corner_available,
    input  logic [127:0] top_edge, left_edge,
    input  logic [7:0]   corner,
    output logic         out_valid,
    input  logic         out_ready,
    output logic [127:0] pixels,
    output logic [3:0]   row_index,
    output logic         out_last, out_error
);
    typedef enum logic [1:0] {IDLE, PREPARE, EMIT} phase_t;
    typedef logic signed [19:0] slope_t;
    phase_t phase;
    logic [1:0] saved_mode;
    logic [127:0] saved_top, saved_left;
    logic [7:0] dc;
    logic [11:0] top_sum, left_sum;
    slope_t horizontal_gradient, vertical_gradient, h_gradient, v_gradient;
    slope_t b, c, plane_b, plane_c, plane_row;

    assign in_ready = !reset && phase == IDLE;
    assign out_valid = !reset && phase == EMIT;
    assign out_last = out_valid && (out_error || row_index == 15);

    function automatic logic [11:0] edge_sum(input logic [127:0] edge_data);
        logic [11:0] total;
        total = 0;
        for (int i = 0; i < 16; i++)
            total += 12'(edge_data[i*8+:8]);
        return total;
    endfunction

    function automatic slope_t gradient(input logic [127:0] edge_data, input logic [7:0] top_left);
        slope_t total, delta;
        total = 0;
        for (int i = 0; i < 7; i++) begin
            delta = slope_t'({1'b0, edge_data[(8+i)*8+:8]}) - slope_t'({1'b0, edge_data[(6-i)*8+:8]});
            total += slope_t'(i + 1) * delta;
        end
        return total + 20'sd8 * (slope_t'({1'b0, edge_data[127:120]}) - slope_t'({1'b0, top_left}));
    endfunction

    function automatic logic [7:0] clip(input slope_t value);
        if (value < 0) return 0;
        if (value > 255) return 255;
        return value[7:0];
    endfunction

    assign top_sum = edge_sum(top_edge);
    assign left_sum = edge_sum(left_edge);
    assign horizontal_gradient = gradient(top_edge, corner);
    assign vertical_gradient = gradient(left_edge, corner);
    assign b = (20'sd5 * h_gradient + 20'sd32) >>> 6;
    assign c = (20'sd5 * v_gradient + 20'sd32) >>> 6;

    always_comb begin
        pixels = '0;
        if (!out_error) begin
            case (saved_mode)
                0: pixels = saved_top;
                1: pixels = {16{saved_left[row_index*8+:8]}};
                2: pixels = {16{dc}};
                3: for (int x = 0; x < 16; x++)
                    pixels[x*8+:8] = clip((plane_row + plane_b * slope_t'(x)) >>> 5);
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
                    h_gradient <= horizontal_gradient;
                    v_gradient <= vertical_gradient;
                    case ({top_available, left_available})
                        2'b11: dc <= 8'((13'(top_sum) + 13'(left_sum) + 13'd16) >> 5);
                        2'b10: dc <= 8'((top_sum + 12'd8) >> 4);
                        2'b01: dc <= 8'((left_sum + 12'd8) >> 4);
                        default: dc <= 128;
                    endcase
                    out_error <= (mode == 0 && !top_available) || (mode == 1 && !left_available) ||
                                 (mode == 3 && !(top_available && left_available && corner_available));
                    row_index <= 0;
                    phase <= PREPARE;
                end
                PREPARE: begin
                    plane_b <= b;
                    plane_c <= c;
                    plane_row <= 20'sd16 * (slope_t'({1'b0, saved_top[127:120]}) +
                                            slope_t'({1'b0, saved_left[127:120]})) + 20'sd16 - 20'sd7 * (b + c);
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
