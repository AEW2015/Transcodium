// Memory adapter returns ordered pairs of four visible bytes plus the request tag.
// A frame finishes when the adapter accepts its final two-byte write.
module p4v2_nv12_down2 #(
    parameter int ADDR_BITS = 64
) (
    input logic clk, rst,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [15:0] cmd_width, cmd_height,
    input logic [ADDR_BITS-1:0] src_y, src_uv, dst_y, dst_uv,
    input logic [31:0] src_y_pitch, src_uv_pitch, dst_y_pitch, dst_uv_pitch,

    output logic req_valid,
    input logic req_ready,
    output logic [ADDR_BITS-1:0] req_top, req_bottom, req_dst,
    output logic req_uv, req_last,

    input logic pair_valid,
    output logic pair_ready,
    input logic [31:0] pair_top, pair_bottom,
    input logic [ADDR_BITS-1:0] pair_dst,
    input logic pair_uv, pair_last,

    output logic wr_valid,
    input logic wr_ready,
    output logic [ADDR_BITS-1:0] wr_addr,
    output logic [15:0] wr_data,
    output logic done_valid, done_error,
    input logic done_ready
);
    logic active, scheduling, uv, write_last;
    logic [15:0] last_x, height, x, rows_left;
    logic [ADDR_BITS-1:0] top_start, bottom_start, dst_start, uv_source, uv_dest;
    logic [ADDR_BITS-1:0] top_cursor, bottom_cursor, dst_cursor;
    logic [31:0] source_pitch, dest_pitch, uv_source_pitch, uv_dest_pitch;
    logic last_group;
    wire [ADDR_BITS-1:0] source_row_pair = ADDR_BITS'(source_pitch) << 1;
    wire [ADDR_BITS-1:0] next_top_start = top_start + source_row_pair;
    wire [ADDR_BITS-1:0] next_bottom_start = bottom_start + source_row_pair;
    wire [ADDR_BITS-1:0] next_dst_start = dst_start + ADDR_BITS'(dest_pitch);
    wire [ADDR_BITS-1:0] first_bottom = src_y + ADDR_BITS'(src_y_pitch);
    wire [ADDR_BITS-1:0] first_uv_bottom = uv_source + ADDR_BITS'(uv_source_pitch);
    assign cmd_ready = !rst && !active && !done_valid;
    assign req_valid = !rst && scheduling;
    // Advance with the accepted sample group. The downstream cache hit can
    // then qualify the next request without a row/address carry chain.
    assign req_top = top_cursor;
    assign req_bottom = bottom_cursor;
    assign req_dst = dst_cursor;
    assign req_uv = uv;
    assign last_group = x == last_x;
    assign req_last = uv && rows_left == 1 && last_group;
    assign pair_ready = !rst && active && (!wr_valid || wr_ready);

    function automatic logic [7:0] average4 (
        input logic [7:0] a, b, c, d
    );
        logic [9:0] rounded;
        rounded = 10'(a) + 10'(b) + 10'(c) + 10'(d) + 10'd2;
        return rounded[9:2];
    endfunction

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 0;
            scheduling <= 0;
            wr_valid <= 0;
            done_valid <= 0;
            done_error <= 0;
        end else begin
            if (done_ready)
                done_valid <= 0;
            if (cmd_valid && cmd_ready) begin
                // NV12 -> NV12 with even visible output dimensions.
                if (cmd_width < 4 || cmd_height < 4 ||
                    cmd_width[1:0] != 0 || cmd_height[1:0] != 0 ||
                    src_y_pitch < 32'(cmd_width) || src_uv_pitch < 32'(cmd_width) ||
                    dst_y_pitch < (32'(cmd_width) >> 1) || dst_uv_pitch < (32'(cmd_width) >> 1)) begin
                    done_valid <= 1;
                    done_error <= 1;
                end else begin
                    done_error <= 0;
                    active <= 1;
                    scheduling <= 1;
                    uv <= 0;
                    x <= 0;
                    last_x <= cmd_width - 16'd4;
                    height <= cmd_height;
                    rows_left <= cmd_height >> 1;
                    top_start <= src_y;
                    bottom_start <= first_bottom;
                    dst_start <= dst_y;
                    top_cursor <= src_y;
                    bottom_cursor <= first_bottom;
                    dst_cursor <= dst_y;
                    source_pitch <= src_y_pitch;
                    dest_pitch <= dst_y_pitch;
                    uv_source <= src_uv;
                    uv_dest <= dst_uv;
                    uv_source_pitch <= src_uv_pitch;
                    uv_dest_pitch <= dst_uv_pitch;
                end
            end
            if (req_valid && req_ready) begin
                if (!last_group) begin
                    x <= x + 16'd4;
                    top_cursor <= top_cursor + ADDR_BITS'(4);
                    bottom_cursor <= bottom_cursor + ADDR_BITS'(4);
                    dst_cursor <= dst_cursor + ADDR_BITS'(2);
                end else begin
                    x <= 0;
                    if (rows_left > 1) begin
                        rows_left <= rows_left - 1'b1;
                        top_start <= next_top_start;
                        bottom_start <= next_bottom_start;
                        dst_start <= next_dst_start;
                        top_cursor <= next_top_start;
                        bottom_cursor <= next_bottom_start;
                        dst_cursor <= next_dst_start;
                    end else if (!uv) begin
                        uv <= 1;
                        rows_left <= height >> 2;
                        top_start <= uv_source;
                        bottom_start <= first_uv_bottom;
                        dst_start <= uv_dest;
                        top_cursor <= uv_source;
                        bottom_cursor <= first_uv_bottom;
                        dst_cursor <= uv_dest;
                        source_pitch <= uv_source_pitch;
                        dest_pitch <= uv_dest_pitch;
                    end else begin
                        scheduling <= 0;
                    end
                end
            end
            if (wr_ready)
                wr_valid <= 0;
            if (pair_valid && pair_ready) begin
                wr_valid <= 1;
                wr_addr <= pair_dst;
                write_last <= pair_last;
                // Byte 0 is the lowest addressed byte on both memory ports.
                wr_data[7:0] <= average4(pair_top[7:0], pair_uv ? pair_top[23:16] : pair_top[15:8],
                                          pair_bottom[7:0], pair_uv ? pair_bottom[23:16] : pair_bottom[15:8]);
                wr_data[15:8] <= average4(pair_uv ? pair_top[15:8] : pair_top[23:16], pair_top[31:24],
                                           pair_uv ? pair_bottom[15:8] : pair_bottom[23:16], pair_bottom[31:24]);
            end
            if (wr_valid && wr_ready && write_last) begin
                active <= 0;
                done_valid <= 1;
            end
        end
    end
endmodule
