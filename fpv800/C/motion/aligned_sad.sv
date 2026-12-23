`timescale 1ns/1ps
// Standalone motion experiment. This module does not instantiate a reference
// memory, produce AV1 syntax or participate in the routed encoder.
// Source arrives in sixteen rows. Candidate columns use the LAST byte layout.
// The stream supplies all 144 columns in order, even if a candidate is masked.
// Index order: centre, left, right, up, down, up-left, up-right, down-left,
// down-right. All offsets are 16 luma samples. Candidate 0 is always valid.
module aligned_sad (
    input logic clk,reset,
    input logic start_valid,
    output logic start_ready,
    input logic [8:0] legal,
    input logic [4:0] visible_cols,
    input logic [7:0] min_gain_per_sample,
    input logic src_valid,
    output logic src_ready,
    input logic [127:0] src_row,
    input logic ref_valid,
    output logic ref_ready,
    input logic [127:0] ref_column,
    output logic [3:0] candidate, column,
    output logic result_valid,
    input logic result_ready,
    output logic [15:0] baseline_sad,best_sad,selected_sad,
    output logic [3:0] selected
);
    typedef enum logic [2:0] {IDLE,LOAD,SCAN,DRAIN,DECIDE,HOLD} state_t;
    state_t state;
    logic [8:0] mask;
    logic [4:0] width;
    logic [15:0] threshold;
    logic [3:0] row;
    logic [127:0] source [0:15];
    logic [5:0] valid;
    logic [7:0] tag [0:5];
    logic [127:0] a,b;
    logic include_col;
    logic [7:0] delta [0:15];
    logic [8:0] pairs [0:7];
    logic [9:0] quartets [0:3];
    logic [10:0] halves [0:1];
    logic [11:0] column_sad;
    logic [15:0] running;
    logic [3:0] winner;
    wire [3:0] ret_id = tag[5][7:4];
    wire [3:0] ret_col = tag[5][3:0];
    wire [15:0] subtotal = (ret_col==0 ? 16'd0 : running) + {4'b0,column_sad};
    wire [15:0] saved = baseline_sad - best_sad;
    assign start_ready = !reset && state == IDLE;
    assign src_ready = !reset && state == LOAD;
    assign ref_ready = !reset && state == SCAN;
    assign result_valid = !reset && state == HOLD;

    // The transpose is local to one source patch. A synchronous RAM adapter
    // should issue the next columns ahead of the input handshake.
    always_ff @(posedge clk) begin
        if (src_valid && src_ready)
            for (int x=0;x<16;x++) source[x][8*row+:8] <= src_row[8*x+:8];
        if (ref_ready && ref_valid) begin
            a <= source[column]; b <= ref_column;
            include_col <= {1'b0,column} < width;
        end
        tag[0] <= {candidate,column};
        for (int n=1;n<6;n++) tag[n] <= tag[n-1];
        for (int k=0;k<16;k++)
            delta[k] <= !include_col ? 0 :
                (a[8*k+:8] >= b[8*k+:8] ? a[8*k+:8]-b[8*k+:8] : b[8*k+:8]-a[8*k+:8]);
        for (int k=0;k<8;k++) pairs[k] <= 9'(delta[2*k])+9'(delta[2*k+1]);
        for (int k=0;k<4;k++) quartets[k] <= 10'(pairs[2*k])+10'(pairs[2*k+1]);
        for (int k=0;k<2;k++) halves[k] <= 11'(quartets[2*k])+11'(quartets[2*k+1]);
        column_sad <= 12'(halves[0])+12'(halves[1]);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            valid <= 0;
        end else begin
            valid <= {valid[4:0],ref_ready && ref_valid};
            case (state)
                IDLE: if (start_valid) begin
                    mask <= legal | 9'd1;
                    width <= visible_cols;
                    threshold <= (16'(visible_cols) * 16'(min_gain_per_sample)) << 4;
                    row <= 0; column <= 0; candidate <= 0;
                    state <= LOAD;
`ifdef VERILATOR
                    if (visible_cols==0 || visible_cols>16) $fatal(1,"invalid width");
`endif
                end
                LOAD: if (src_valid) begin
                    row <= row+1'b1;
                    if (&row) state <= SCAN;
                end
                SCAN: if (ref_valid) begin
                    column <= column+1'b1;
                    if (&column) begin
                        if (candidate==8) state <= DRAIN;
                        else candidate <= candidate + 1'b1;
                    end
                end
                DECIDE: begin
                    selected <= saved>=threshold ? winner : 0;
                    selected_sad <= saved>=threshold ? best_sad : baseline_sad;
                    state <= HOLD;
                end
                HOLD: if (result_ready) state <= IDLE;
                default: ;
            endcase
            if (valid[5]) begin
                running <= subtotal;
                if (&ret_col) begin
                    if (ret_id==0) baseline_sad <= subtotal;
                    if (ret_id==0 || (mask[ret_id] && subtotal<best_sad)) begin
                        winner <= ret_id; best_sad <= subtotal;
                    end
                    if (ret_id==8) state <= DECIDE;
                end
            end
        end
    end
endmodule
