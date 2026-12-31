// Convert the native 10-bit 4:2:2 column interface to 8-bit NV12.
// Each output byte advances by one 3,840-byte destination row. The byte
// offset includes the Cb/Cr byte position inside each interleaved UV pair.
module p4v2_prores_nv12 (
    input  logic clk, rst,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [1:0] pixel_plane,
    input  logic [11:0] pixel_x, pixel_y,
    input  logic [79:0] pixels,
    output logic write_valid,
    input  logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [63:0] write_data,
    output logic [1:0] write_plane,
    output logic [11:0] write_x, write_y
);
    localparam logic [23:0] UV_BASE = 24'd8294400;
    logic valid, advance;
    logic [11:0] row;
    logic [23:0] row_offset, destination;
    logic chroma;

    assign write_valid = !rst && valid;
    assign advance = !valid || write_ready;
    assign pixel_ready = !rst && advance;
    assign chroma = pixel_plane != 0;
    assign row = chroma ? {1'b0, pixel_y[11:1]} : pixel_y;
    assign row_offset = {row, 12'd0} - {4'd0, row, 8'd0};
    assign destination = chroma ? (UV_BASE + row_offset + {11'd0, pixel_x, 1'b0}
                                   + (pixel_plane == 2 ? 24'd1 : 24'd0)) :
                                 (row_offset + {12'd0, pixel_x});

    function automatic logic [7:0] normalize_luma(input logic [9:0] sample);
        logic [10:0] rounded;
        begin
            rounded = {1'b0, sample} + 11'd2;
            // Preserve highlight and below-black detail from the 10-bit
            // decoder (4..1019). Its rounded 8-bit range is 1..255.
            // Saturate only on out-of-contract input. No range remap.
            normalize_luma = rounded[10] ? 8'hff : rounded[9:2];
        end
    endfunction

    function automatic logic [7:0] normalize_chroma(input logic [9:0] a, b);
        logic [11:0] rounded;
        begin
            rounded = {2'd0, a} + {2'd0, b} + 12'd4;
            if (rounded[11:3] < 9'd16) normalize_chroma = 8'd16;
            else if (rounded[11:3] > 9'd240) normalize_chroma = 8'd240;
            else normalize_chroma = rounded[10:3];
        end
    endfunction

    always_ff @(posedge clk) begin
        if (rst)
            valid <= 1'b0;
        else if (advance)
            valid <= pixel_valid;
        if (advance) begin
            write_offset <= destination;
            write_count <= chroma ? 4'd4 : 4'd8;
            write_plane <= pixel_plane;
            write_x <= pixel_x;
            write_y <= row;
            if (chroma) begin
                for (int i = 0; i < 4; i++)
                    write_data[8*i +: 8] <= normalize_chroma(pixels[20*i +: 10], pixels[20*i+10 +: 10]);
                write_data[63:32] <= 0;
            end else begin
                for (int i = 0; i < 8; i++)
                    write_data[8*i +: 8] <= normalize_luma(pixels[10*i +: 10]);
            end
        end
    end
endmodule
