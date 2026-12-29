`timescale 1ns/1ps
`define LATTICE_LUT4
// AV2 v1.0.0 §8.2. Seven parallel ascending Q15 edges per distribution.
// Key pictures start from ROM. For inter, only the per-pass bitmap
// is cleared at stage reset. First use takes live history or falls back to ROM.
// Coding consumes the old distribution. Updates commit once per input
// transfer, independently of any subsequent output stalls.
module av2_adaptive (
    input logic clk, reset, q1, save_context, decay, input logic [7:0] decay_row,
    input logic in_valid, in_last, in_literal,
    output logic in_ready,
    input logic [7:0] base_row,
    input logic [3:0] in_symbol,
    input logic [4:0] in_nsyms,
    input logic [14:0] in_lo, in_hi,
    output logic out_valid, out_last, out_literal,
    input logic out_ready,
    output logic [3:0] out_symbol,
    output logic [4:0] out_nsyms,
    output logic [14:0] out_lo, out_hi, frozen_lo, frozen_hi
);
`ifdef LATTICE_LUT4
    localparam bit FREE_WRITEBACK = 1;
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [110:0] bank [0:255];
`else
    localparam bit FREE_WRITEBACK = 0;
    (* ram_style="distributed" *) logic [110:0] bank [0:255];
`endif
    logic [255:0] used;
    // At load, decay all counters to floor(3*count/4), including inactive rows
    // at picture boundaries. A dry pass resets used and never publishes.
    // After a fault the next picture must be a fresh key.
    (* ram_style="block",syn_ramstyle="block_ram" *) logic [104:0] prev_edges[0:255];
    logic [255:0] live;
    logic prior;
    (* ram_style="distributed" *) logic [5:0] tally[0:255];
    logic [5:0] previous_count;
    logic decay13=1'b0;
    logic [7:0] index13;
    logic [5:0] decayed13;
    wire [5:0] last_count=tally[decay ? decay_row : in_row];
    wire [7:0] scaled={2'b0,last_count}+{1'b0,last_count,1'b0};
    always_ff @(posedge clk) begin
        decay13<=decay;
        index13<=decay_row;
        decayed13<=scaled[7:2];
        if(decay13)tally[index13]<=decayed13;
        else if(commit && !reset && save_context)tally[address]<=activations;
        if(issue)previous_count<=last_count;
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(decay13)begin
        assert(!issue && !(commit && !reset && save_context));
        if(decay)assert(index13!=decay_row);
    end
`endif
    logic [104:0] inherited;
    always_ff @(posedge clk) if(issue)begin
        prior<=live[in_row];
        inherited<=prev_edges[in_row];
    end
    
    wire [7:0] in_row=base_row;
    // Two elastic stages. The update takes two more edges after issue.
    // Bypass bits have no context and may enter on every clock.
    logic [1:0] busy;
    logic valid, last, literal, seen;
    logic [3:0] sym;
    logic [4:0] n;
    logic [14:0] lo, hi;
    logic [7:0] row;
    logic [11:0] shifts;
    logic [104:0] seed;
    logic [110:0] saved;
    wire shift_output = !out_valid || out_ready;
    // The two-cycle coder can request the same context on its write
    // edge. Forward that edge's new distribution after the RAM read.
`ifdef LATTICE_RANGE2
    localparam bit FORWARD = 1;
`else
    localparam bit FORWARD = 0;
`endif
    logic collision;
    logic [110:0] bypass;
    wire available = FORWARD ? !busy[0] || row != in_row : busy == 0;
    assign in_ready = !reset && (!valid || shift_output) && (in_literal || available);
    wire issue = in_valid && in_ready;
    logic prepare, commit;
    logic [7:0] address;
    wire write_hit = commit && address == in_row;
`ifdef LATTICE_LUT4
    // Both memories supply the first elastic stage. No extra output
    // register: a pending same-row write must win on this very edge.
    av2_adaptive_tables init (
        .clk, .enable(issue), .row(in_row), .q1, .initial_cdf(seed), .rates(shifts)
    );
    always_ff @(posedge clk)
        if (issue && !write_hit) saved <= bank[in_row];
`else
    wire [104:0] initial_cdf;
    wire [11:0] rates;
    av2_adaptive_tables init (.row(in_row), .q1, .initial_cdf, .rates);
`endif
    wire [5:0] count = FORWARD && collision ? bypass[110:105] : seen ? saved[110:105] : prior ? previous_count : 0;
    wire [104:0] edges = FORWARD && collision ? bypass[104:0] : seen ? saved[104:0] : prior ? inherited : seed;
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
            if (shift_output) out_valid <= valid;
        end
    end

    // Only the valid flags need reset. Hold the payload, including the
    // forwarded word, across stalls at either elastic stage.
    always_ff @(posedge clk) begin
        if (issue) begin
            {sym,n,last,literal} <= {in_symbol,in_nsyms,in_last,in_literal};
            {lo,hi} <= {in_lo,in_hi};
            row <= in_row;
            seen <= used[in_row];
`ifndef LATTICE_LUT4
            shifts <= rates;
            seed <= initial_cdf;
            saved <= bank[in_row];
`endif
        end
        if (shift_output) begin
            {out_symbol,out_nsyms,out_last,out_literal} <= {sym,n,last,literal};
            {frozen_lo,frozen_hi} <= {lo,hi};
            // Explicit constant slices avoid ambiguous index width in synthesis.
            case (sym[2:0])
                3'd0: {out_lo,out_hi} <= {padded[119:105],padded[14:0]};
                3'd1: {out_lo,out_hi} <= {padded[14:0],padded[29:15]};
                3'd2: {out_lo,out_hi} <= {padded[29:15],padded[44:30]};
                3'd3: {out_lo,out_hi} <= {padded[44:30],padded[59:45]};
                3'd4: {out_lo,out_hi} <= {padded[59:45],padded[74:60]};
                3'd5: {out_lo,out_hi} <= {padded[74:60],padded[89:75]};
                3'd6: {out_lo,out_hi} <= {padded[89:75],padded[104:90]};
                3'd7: {out_lo,out_hi} <= {padded[104:90],padded[119:105]};
            endcase
        end
    end

    logic [5:0] activations;
    logic [104:0] old;
    logic [3:0] amount, token;
    wire [104:0] updated;
    always_ff @(posedge clk) if (issue) begin
        collision <= write_hit;
        bypass <= {activations,updated};
    end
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
            if (commit) used[address] <= 1;
        end
    end
    // Writeback and same-edge forwarding are both qualified by commit
    // (the previous prepare). Other cycles need no payload enable.
    always_ff @(posedge clk) if (FREE_WRITEBACK || prepare) begin
        address <= row;
        old <= edges;
        activations <= count[5] ? count : count + 1'b1;
        amount <= rate;
        token <= sym;
    end
    always_ff @(posedge clk)
        if (commit && !reset) bank[address] <= {activations,updated};
    always_ff @(posedge clk) begin
        if(!q1)live<=0;
        else if(commit && !reset && save_context)live[address]<=1;
        if(commit && !reset && save_context)prev_edges[address]<=updated;
    end
endmodule
