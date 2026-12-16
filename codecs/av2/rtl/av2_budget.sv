`timescale 1ns/1ps
// Tile bytes for the 29 pictures preceding the one being coded. Keep the
// history across successful keyframes, clear it on discontinuity. The 24-bit
// sum accommodates 29 full 19-bit entries. No uncompressed data is retained.
module av2_budget (
    input logic clk, reset, commit,
    input logic [18:0] length,
    output logic thin_key, tight_inter
);
    (* ram_style = "distributed" *) logic [18:0] history [0:28];
    logic [4:0] cursor;
    logic full;
    logic [23:0] total;
    wire [18:0] oldest = full ? history[cursor] : 0;
    assign thin_key = total >= 24'd614400;
    assign tight_inter = total >= 24'd704512;
    always_ff @(posedge clk) begin
        if (reset) begin
            cursor <= 0;
            full <= 0;
            total <= 0;
        end else if (commit) begin
            history[cursor] <= length;
            total <= total - 24'(oldest) + 24'(length);
            cursor <= cursor == 28 ? 0 : cursor + 1'b1;
            if (cursor == 28) full <= 1;
        end
    end
endmodule
