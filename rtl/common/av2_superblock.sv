`timescale 1ns/1ps
// Two 16-record banks let prediction run ahead of syntax by one superblock.
// EARLY releases a written prefix when splitting is already certain. The
// registered output holds the last record while its bank is reused.
module av2_superblock #(parameter bit EARLY = 0) (
    input logic clk, reset, key,
    input logic in_valid,
    output logic in_ready,
    input logic [496:0] in_data,
    output logic out_valid, merge_sb,
    input logic out_ready,
    output logic [496:0] out_data
);
`ifdef LATTICE_LUT4
    // Avant has spare block memories. Keep this 497-bit read mux off fabric.
    (* ram_style = "block", syn_ramstyle = "block_ram" *) logic [496:0] records [0:31];
`else
    (* ram_style = "distributed" *) logic [496:0] records [0:31];
`endif
    logic [4:0] wr, rd;
    logic [1:0] committed, empty_sb;
    logic empty_prefix;
    wire empty_record = !(|in_data);
    // Never read the address currently being written. A partial zero inter
    // must wait for all 16 records to determine its merge tag.
    wire prefix_ready = EARLY && (key || !empty_prefix) &&
                        rd[4] == wr[4] && rd != wr;
    wire pop = (!out_valid || out_ready) && (committed[rd[4]] || prefix_ready);
    assign in_ready = !reset && !committed[wr[4]];

    always_ff @(posedge clk) begin
        if (in_valid && in_ready) records[wr] <= in_data;
        if (pop) out_data <= records[rd];
        if (reset) begin
            wr <= 0;
            rd <= 0;
            committed <= 0;
            empty_prefix <= 1;
            out_valid <= 0;
            merge_sb <= 0;
        end else begin
            if (in_valid && in_ready) begin
                wr <= wr + 1'b1;
                empty_prefix <= (&wr[3:0]) || (empty_prefix && empty_record);
                if (&wr[3:0]) begin
                    committed[wr[4]] <= 1;
                    empty_sb[wr[4]] <= !key && empty_prefix && empty_record;
                end
            end
            if (!out_valid || out_ready) out_valid <= pop;
            if (pop) begin
                rd <= rd + 1'b1;
                merge_sb <= committed[rd[4]] && empty_sb[rd[4]];
                if (&rd[3:0]) committed[rd[4]] <= 0;
            end
        end
    end
endmodule
