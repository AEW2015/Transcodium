// Scale normalized 4K NV12 columns as they leave the native ProRes decoder.
// Two input columns and two input rows produce each output byte. Each output
// address advances by one 1,920-byte row for every active lane.
module p4v2_prores_half_nv12_columns (
    input logic clk, rst, clear_picture,
    input logic in_valid,
    output logic in_ready,
    input logic [1:0] in_plane,
    input logic [11:0] in_x, in_y,
    input logic [3:0] in_count,
    input logic [63:0] in_data,
    output logic write_valid,
    input logic write_ready,
    output logic [23:0] write_offset,
    output logic [3:0] write_count,
    output logic [31:0] write_data,
    output logic [2:0] write_row,
    output logic half_waiting, fault
);
    localparam logic [23:0] HD_UV = 24'd2073600;
    logic pending;
    logic [63:0] left;
    logic [1:0] left_plane;
    logic [11:0] left_x, left_y;
    logic chroma, shape_ok, matched, output_space;
    logic [10:0] x2, y2;
    logic [23:0] row_offset, col_offset;

    assign chroma = in_plane != 0;
    assign shape_ok = chroma ? (in_plane != 3 && in_count == 4 && in_x < 1920 &&
                                in_y < 1080 && in_y[1:0] == 0) :
                               (in_count == 8 && in_x < 3840 && in_y < 2160 && in_y[2:0] == 0);
    assign matched = half_waiting && left_plane == in_plane && left_y == in_y && left_x + 1'b1 == in_x;
    assign x2 = in_x[11:1];
    assign y2 = in_y[11:1];
    assign row_offset = {2'd0,y2,11'd0} - {6'd0,y2,7'd0};
    assign col_offset = chroma ? HD_UV + {12'd0,x2,in_plane[1]} : {13'd0,x2};
    assign output_space = !pending || write_ready;
    assign in_ready = !rst && output_space;
    assign write_valid = !rst && pending;

    function automatic logic [7:0] box(input logic [7:0] a, b, c, d);
        logic [9:0] sum;
        sum = {2'd0,a} + {2'd0,b} + {2'd0,c} + {2'd0,d} + 10'd2;
        return sum[9:2];
    endfunction

    always_ff @(posedge clk) begin
        if (rst || clear_picture) begin
            half_waiting <= 0;
            fault <= 0;
            pending <= 0;
        end else begin
            if (write_ready) pending <= 0;
            if (in_valid && in_ready && !fault) begin
                if (!shape_ok || (in_x[0] ? !matched : half_waiting)) begin
                    fault <= 1;
                end else if (in_x[0]) begin
                    half_waiting <= 0;
                    pending <= 1;
                    write_count <= in_count >> 1;
                    write_offset <= row_offset + col_offset;
                    write_row <= y2[2:0];
                    for (int row = 0; row < 4; row++) begin
                        write_data[8*row+:8] <= chroma && row >= 2 ? 8'd0 :
                            box(left[16*row+:8],left[16*row+8+:8],in_data[16*row+:8],in_data[16*row+8+:8]);
                    end
                end else begin
                    half_waiting <= 1;
                    left <= in_data;
                    left_plane <= in_plane;
                    left_x <= in_x;
                    left_y <= in_y;
                end
            end
        end
    end
endmodule
