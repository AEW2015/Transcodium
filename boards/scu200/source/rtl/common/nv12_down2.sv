`timescale 1ns/1ps

// 2:1 box decimation in both axes. Input raster is the complete Y plane,
// then the complete interleaved UV plane. WIDTH and HEIGHT are multiples of 4.
// Two Y pixels use bytes 0,1. Two UV pixels use bytes 0,1,2,3 = U0,V0,U1,V1.
// PACKED_LUMA accepts four Y bytes and returns two Y bytes per transfer.
// UV always uses four input bytes and two output bytes, little endian.
module nv12_down2 #(
    parameter integer WIDTH = 3840,
    parameter integer HEIGHT = 2160,
    parameter bit PACKED_LUMA = 0
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        s_valid,
    output wire        s_ready,
    input  wire [31:0] s_data,
    output reg         m_valid,
    input  wire        m_ready,
    output reg  [15:0] m_data,
    output reg         m_uv,
    output reg         m_last
);
    localparam integer Y_BEATS_PER_ROW = WIDTH / (PACKED_LUMA ? 4 : 2);
    localparam integer X_BITS = Y_BEATS_PER_ROW > 1 ? $clog2(Y_BEATS_PER_ROW) : 1;
    localparam integer Y_BITS = $clog2(HEIGHT);
    localparam [X_BITS-1:0] Y_LAST_X  = X_BITS'(Y_BEATS_PER_ROW - 1);
    localparam [X_BITS-1:0] UV_LAST_X = X_BITS'(WIDTH / 4 - 1);
    localparam [Y_BITS-1:0] Y_LAST_Y  = Y_BITS'(HEIGHT - 1);
    localparam [Y_BITS-1:0] UV_LAST_Y = Y_BITS'(HEIGHT / 2 - 1);

    if (WIDTH < 4 || HEIGHT < 4 || WIDTH % 4 != 0 || HEIGHT % 4 != 0) begin
        initial $fatal(1, "nv12_down2 requires positive dimensions divisible by four");
    end

    reg [X_BITS-1:0] x;
    reg [Y_BITS-1:0] y;
    reg uv_plane;
    wire last_x = x == (uv_plane ? UV_LAST_X : Y_LAST_X);
    wire last_y = y == (uv_plane ? UV_LAST_Y : Y_LAST_Y);

    // Horizontal pair sums range from 0 through 510. The luma and chroma
    // raster walks share one 18-bit synchronous single-port line memory.
    wire [7:0] second_sample = uv_plane ? s_data[23:16] : s_data[15:8];
    wire [8:0] lo_sum = {1'b0, s_data[7:0]} + {1'b0, second_sample};
    wire [7:0] third_sample = PACKED_LUMA && !uv_plane ? s_data[23:16] : s_data[15:8];
    wire [8:0] hi_sum = {1'b0, third_sample} + {1'b0, s_data[31:24]};
    (* ram_style = "block" *) reg [17:0] line_sum [0:Y_BEATS_PER_ROW-1];

    wire advance = !m_valid || m_ready;
    assign s_ready = advance && !rst;
    wire accept = s_valid && s_ready;
    reg [17:0] upper_sum;
    reg [17:0] lower_sum;
    reg pair_valid, pair_uv, pair_last;

    // Even rows overwrite each location before its first read, including
    // after reset. Keeping reset out of this port lets it infer block RAM.
    always @(posedge clk) begin
        if (accept) begin
            if (y[0]) begin
                upper_sum <= line_sum[x];
                lower_sum <= {hi_sum, lo_sum};
            end else begin
                line_sum[x] <= {hi_sum, lo_sum};
            end
        end
    end

    // (a + b + c + d + 2) / 4 fits in ten bits, including rounding.
    function automatic [7:0] average(input [8:0] upper, input [8:0] lower);
        reg [9:0] rounded;
        begin
            rounded = {1'b0, upper} + {1'b0, lower} + 10'd2;
            average = rounded[9:2];
        end
    endfunction

    always @(posedge clk) begin
        if (rst) begin
            x <= 0;
            y <= 0;
            uv_plane <= 1'b0;
            pair_valid <= 1'b0;
            pair_uv <= 1'b0;
            pair_last <= 1'b0;
            m_valid <= 1'b0;
            m_uv <= 1'b0;
            m_last <= 1'b0;
            m_data <= 0;
        end else if (advance) begin
            m_valid <= pair_valid;
            if (pair_valid) begin
                m_data[7:0] <= average(upper_sum[8:0], lower_sum[8:0]);
                m_data[15:8] <= pair_uv || PACKED_LUMA ? average(upper_sum[17:9], lower_sum[17:9]) : 8'b0;
                m_uv <= pair_uv;
                m_last <= pair_last;
            end

            pair_valid <= accept && y[0];
            if (accept) begin
                pair_uv <= uv_plane;
                pair_last <= uv_plane && last_x && last_y;
                if (last_x) begin
                    x <= 0;
                    if (last_y) begin
                        y <= 0;
                        uv_plane <= !uv_plane;
                    end else begin
                        y <= y + 1'b1;
                    end
                end else begin
                    x <= x + 1'b1;
                end
            end
        end
    end
endmodule
