// Accept four or eight consecutive planar pixels per beat. A row-pair FIFO
// absorbs the output burst on odd input rows. Both chroma and luma rows
// contain whole input beats.
module planar_box2_packed #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int FIFO_LOG2 = 11,
    parameter int INPUT_BYTES = 4
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [8*INPUT_BYTES-1:0] in_pixel,
    output logic out_valid,
    input logic out_ready,
    output logic [2*INPUT_BYTES-1:0] out_pixel,
    output logic out_last
);
    localparam int X_BITS = $clog2(WIDTH/INPUT_BYTES) > 0 ? $clog2(WIDTH/INPUT_BYTES) : 1;
    localparam int HORIZONTAL_BITS = 9*(INPUT_BYTES/2);
    localparam int OUTPUT_BITS = 2*INPUT_BYTES;
    localparam int PAIR_BITS = 2*OUTPUT_BITS;
    initial begin
        if (!(INPUT_BYTES inside {4,8}) || WIDTH%(2*INPUT_BYTES)!=0 || HEIGHT%4!=0)
            $error("invalid geometry for packed box scaling");
    end
    localparam int Y_BITS = $clog2(HEIGHT);
    logic [X_BITS-1:0] x;
    logic [Y_BITS-1:0] y;
    logic [1:0] plane;
    logic [HORIZONTAL_BITS-1:0] row [WIDTH/INPUT_BYTES];
    logic [HORIZONTAL_BITS-1:0] previous_row, current_row, horizontal;
    logic [PAIR_BITS-1:0] vertically_averaged;
    logic stage_valid, stage_last, advance, accepted, last_x, last_y;

    localparam int FIFO_DEPTH = 1 << FIFO_LOG2;
    logic [PAIR_BITS:0] queue [FIFO_DEPTH], read_word;
    logic [FIFO_LOG2-1:0] read_pos, write_pos;
    logic [FIFO_LOG2:0] queued;
    logic full, push, pop, word_valid, upper_half, empty_write;
    assign full = queued == (FIFO_LOG2+1)'(FIFO_DEPTH);
    assign advance = !stage_valid || !full;
    assign in_ready = !rst && advance;
    assign accepted = in_valid && in_ready;
    assign last_x = x == X_BITS'(plane == 0 ? WIDTH/INPUT_BYTES-1 : WIDTH/(2*INPUT_BYTES)-1);
    assign last_y = y == Y_BITS'(plane == 0 ? HEIGHT-1 : HEIGHT/2-1);
    for (genvar lane=0; lane<INPUT_BYTES/2; ++lane) begin : box
        wire [9:0] rounded = {1'b0,previous_row[9*lane+:9]} +
                             {1'b0,current_row[9*lane+:9]} + 10'd2;
        assign horizontal[9*lane+:9] = {1'b0,in_pixel[16*lane+:8]} +
                                       {1'b0,in_pixel[16*lane+8+:8]};
        assign vertically_averaged[8*lane+:8] = rounded[9:2];
    end
    assign push = !rst && stage_valid && !full;
    // An inferred RAM can prefetch with its read port enabled on the first
    // write into an empty queue. Allow one cycle to reread that address
    // after the write before using the registered RAM output.
    assign pop = !rst && queued != 0 && !empty_write && (!word_valid || (out_ready && upper_half));
    assign out_valid = !rst && word_valid;
    assign out_pixel = upper_half ? read_word[PAIR_BITS-1:OUTPUT_BITS] : read_word[OUTPUT_BITS-1:0];
    assign out_last = out_valid && upper_half && read_word[PAIR_BITS];

    always_ff @(posedge clk) begin
        if (accepted) begin
            if (y[0]) begin
                previous_row <= row[x];
                current_row <= horizontal;
            end else row[x] <= horizontal;
        end
        if (push) queue[write_pos] <= {stage_last,vertically_averaged};
        if (pop) read_word <= queue[read_pos];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            x <= 0;
            y <= 0;
            plane <= 0;
            stage_valid <= 0;
            stage_last <= 0;
            read_pos <= 0;
            write_pos <= 0;
            queued <= 0;
            empty_write <= 0;
            word_valid <= 0;
            upper_half <= 0;
        end else begin
            empty_write <= push && queued == 0;
            if (advance) begin
                stage_valid <= accepted && y[0];
                stage_last <= last_x && last_y && plane == 2;
                if (accepted) begin
                    if (!last_x) x <= x + 1'b1;
                    else begin
                        x <= 0;
                        if (!last_y) y <= y + 1'b1;
                        else begin
                            y <= 0;
                            plane <= plane == 2 ? 0 : plane + 1'b1;
                        end
                    end
                end
            end
            if (push) write_pos <= write_pos + 1'b1;
            if (pop) begin
                read_pos <= read_pos + 1'b1;
                word_valid <= 1;
                upper_half <= 0;
            end else if (out_valid && out_ready) begin
                word_valid <= !upper_half;
                upper_half <= !upper_half;
            end
            queued <= queued + (FIFO_LOG2+1)'(push) - (FIFO_LOG2+1)'(pop);
        end
    end
endmodule
