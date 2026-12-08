module au4_raster_direct_trace (
    input logic clk, valid,
    input logic [15:0] address,
    input logic a_valid, b_valid, c_valid, a_l1, b_l1, c_l1, diagonal_fallback,
    input logic signed [15:0] a_x, a_y, b_x, b_y, c_x, c_y
);
    integer trace;
    initial begin
        trace = $fopen("au4-raster-direct.log", "w");
        if (trace == 0) $fatal(1, "could not create the native raster motion trace");
    end
    always @(posedge clk) begin
        if (valid) begin
            $fwrite(trace, "%0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d\n",
                    address, a_valid, a_l1, a_x, a_y, b_valid, b_l1, b_x, b_y,
                    c_valid, c_l1, c_x, c_y, diagonal_fallback);
            $fflush(trace);
        end
    end
endmodule

bind sony_b_intra_tb au4_raster_direct_trace observe_raster (
    .clk, .address(macroblock_address),
    .valid(!reset && entropy.motion_difference.phase == 2'd1 && entropy.motion_difference.raster_saved),
    .a_valid(entropy.motion_difference.a.available), .a_l1(entropy.motion_difference.a.list_l1),
    .a_x(entropy.motion_difference.a.mv_x), .a_y(entropy.motion_difference.a.mv_y),
    .b_valid(entropy.motion_difference.b.available), .b_l1(entropy.motion_difference.b.list_l1),
    .b_x(entropy.motion_difference.b.mv_x), .b_y(entropy.motion_difference.b.mv_y),
    .c_valid(entropy.motion_difference.c.available), .c_l1(entropy.motion_difference.c.list_l1),
    .c_x(entropy.motion_difference.c.mv_x), .c_y(entropy.motion_difference.c.mv_y),
    .diagonal_fallback(!entropy.motion_difference.c_candidate.present)
);
