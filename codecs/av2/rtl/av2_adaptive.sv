`timescale 1ns/1ps
// AV2 v1.0.0 §8.2. Seven parallel ascending Q15 edges per distribution.
// A tile starts with no inherited probabilities. Only the valid bitmap
// is cleared at reset/abort. The first read of each row selects the ROM.
// Coding consumes the old distribution. Updates commit once per input
// transfer, independently of any subsequent output stalls.
module av2_adaptive (
    input logic clk, reset, q1,
    input logic in_valid, in_last, in_literal,
    output logic in_ready,
    input logic [6:0] in_row,
    input logic [3:0] in_symbol,
    input logic [4:0] in_nsyms,
    input logic [14:0] in_lo, in_hi,
    output logic out_valid, out_last, out_literal,
    input logic out_ready,
    output logic [3:0] out_symbol,
    output logic [4:0] out_nsyms,
    output logic [14:0] out_lo, out_hi, frozen_lo, frozen_hi
);
    wire [104:0] initial_cdf;
    wire [11:0] rates;
    av2_adaptive_tables init (.row(in_row), .q1, .initial_cdf, .rates);
    (* ram_style="distributed" *) logic [110:0] bank [0:127];
    logic [127:0] used;

    // Two elastic stages. The update takes two more edges after issue.
    // Bypass bits have no context and may enter on every clock.
    logic [1:0] busy;
    logic valid, last, literal, seen;
    logic [3:0] sym;
    logic [4:0] n;
    logic [14:0] lo, hi;
    logic [6:0] row;
    logic [11:0] shifts;
    logic [104:0] seed;
    logic [110:0] saved;
    wire shift_output = !out_valid || out_ready;
    assign in_ready = !reset && (!valid || shift_output) && (in_literal || busy == 0);
    wire issue = in_valid && in_ready;
    wire [5:0] count = seen ? saved[110:105] : 0;
    wire [104:0] edges = seen ? saved[104:0] : seed;
    wire [3:0] rate = count[5] ? shifts[11:8] : count[4] ? shifts[7:4] : shifts[3:0];
    wire [119:0] padded = {15'b0,edges};

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            valid <= 0;
            out_valid <= 0;
        end else begin
            busy <= {busy[0],issue && !in_literal};
            if (!valid || shift_output) valid <= issue;
            if (issue) begin
                {sym,n,last,literal} <= {in_symbol,in_nsyms,in_last,in_literal};
                {lo,hi} <= {in_lo,in_hi};
                row <= in_row;
                shifts <= rates;
                seed <= initial_cdf;
                seen <= used[in_row];
                saved <= bank[in_row];
            end
            if (shift_output) begin
                out_valid <= valid;
                {out_symbol,out_nsyms,out_last,out_literal} <= {sym,n,last,literal};
                {frozen_lo,frozen_hi} <= {lo,hi};
                out_lo <= padded[15*(sym[2:0]-3'd1)+:15];
                out_hi <= padded[15*sym[2:0]+:15];
            end
        end
    end

    logic prepare, commit;
    logic [6:0] address;
    logic [5:0] activations;
    logic [104:0] old;
    logic [3:0] amount, token;
    wire [104:0] updated;
    for (genvar j=0; j<7; j++) begin : update_edge
        wire [14:0] v = old[j*15+:15];
        wire [15:0] distance_to_top = 16'h8000 - {1'b0,v};
        wire [14:0] step = 15'(((token > j) ? {1'b0,v} : distance_to_top) >> amount);
        assign updated[j*15+:15] = token > j ? v - step : v + step;
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            used <= 0;
            prepare <= 0;
            commit <= 0;
        end else begin
            prepare <= issue && !in_literal;
            commit <= prepare;
            if (prepare) begin
                address <= row;
                old <= edges;
                activations <= count[5] ? count : count + 1'b1;
                amount <= rate;
                token <= sym;
            end
            if (commit) used[address] <= 1;
        end
    end
    always_ff @(posedge clk)
        if (commit && !reset) bank[address] <= {activations,updated};
endmodule
