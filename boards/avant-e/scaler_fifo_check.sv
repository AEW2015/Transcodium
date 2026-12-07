// SPDX-License-Identifier: 0BSD
module scaler_fifo_check (
    input logic clk, rst, push, empty, pop
);
    // The Lattice RAM prefetch can see old data when its read address
    // coincides with the first write. Give it a clean read cycle.
    assert property (@(posedge clk) disable iff (rst)
        (push && empty) |=> !pop
    ) else $fatal(1, "scaler FIFO popped before the RAM could reread its first word");
endmodule

bind planar_box2_packed scaler_fifo_check check_empty_refill (
    .clk(clk), .rst(rst), .push(push), .empty(queued == 0), .pop(pop)
);
