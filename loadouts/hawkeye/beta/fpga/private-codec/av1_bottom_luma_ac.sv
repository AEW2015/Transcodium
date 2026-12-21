// Reuse one signed horizontal AC selector across the 30 bottom-edge luma
// superblocks. Each source column contributes exactly 56 visible samples.
module p4v2_av1_bottom_luma_ac (
    input logic clk, rst,
    input logic sample_valid, first_line,
    input logic [10:0] sample_x,
    input logic [7:0] sample,
    input logic start,
    input logic [4:0] block_col,
    input logic signed [12:0] dc_level,
    input logic [7:0] predictor,
    output logic valid,
    output logic [2:0] selection,
    output logic [7:0] right_edge,
    input logic query_row,
    output logic [7:0] query_pixel
);
    typedef enum logic [2:0] {IDLE, LOAD, START_SCORE, SCORE, SAVE, DONE} state_t;
    state_t state;
    logic [13:0] totals [0:1919], total_q;
    logic [7:0] decoded_row [0:1919];
    logic [10:0] read_address, sample_address_q, query_col;
    logic [7:0] sample_q, candidate_pixel;
    logic [5:0] column, load_column_q;
    logic write_sample, init_sample, load_q, score_valid;

    assign read_address = state==LOAD ? {block_col,column} : sample_x;
    assign valid = state==DONE;
    assign query_pixel = decoded_row[query_col];

    // A registered read and delayed write make a single dual-port sum RAM.
    // Successive samples have different x, including at scanline boundaries.
    always_ff @(posedge clk) begin
        total_q <= totals[read_address];
        write_sample <= sample_valid && !rst;
        init_sample <= first_line;
        sample_q <= sample;
        sample_address_q <= sample_x;
        if(write_sample)
            totals[sample_address_q] <= (init_sample ? 14'd0 : total_q) + 14'(sample_q);
        load_q <= state==LOAD && !rst;
        load_column_q <= column;
        if(state==SAVE)
            decoded_row[{block_col,column}] <= candidate_pixel;
        if(rst || !query_row || query_col==1919) query_col <= 0;
        else query_col <= query_col+1'b1;
    end
    p4v2_av1_luma_ac64 #(.VISIBLE_ROWS(56),.LOAD_TOTALS(1)) ac (
        .clk,.rst,.sample_valid(load_q),.first_row(1'b0),.sample_x(load_column_q),
        .sample_data(8'd0),.sample_total(total_q),.start(state==START_SCORE),
        .dc_level,.predictor,.valid(score_valid),.selection,
        .query_x(column),.reconstructed(candidate_pixel)
    );
    always_ff @(posedge clk) begin
        if(rst) begin state<=IDLE; column<=0; end
        else case(state)
            IDLE, DONE: if(start) begin column<=0; state<=LOAD; end
            LOAD: if(column==63) state<=START_SCORE;
                  else column<=column+1'b1;
            START_SCORE: state<=SCORE;
            SCORE: if(score_valid) begin column<=0; state<=SAVE; end
            SAVE: if(column==63) begin right_edge<=candidate_pixel; state<=DONE; end
                  else column<=column+1'b1;
            default: state<=IDLE;
        endcase
    end
endmodule
