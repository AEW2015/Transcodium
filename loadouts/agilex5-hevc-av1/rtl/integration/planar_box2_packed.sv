// Four consecutive planar pixels in, one planar pixel out. A row-pair FIFO
// absorbs the burst of two output samples per beat on every odd source row.
// WIDTH is a positive multiple of eight and HEIGHT a multiple of four.
module planar_box2_packed #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int FIFO_LOG2 = 11
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [31:0] in_pixel,
    output logic out_valid,
    input logic out_ready,
    output logic [7:0] out_pixel,
    output logic out_last
);
    localparam int X_BITS = $clog2(WIDTH/4) > 0 ? $clog2(WIDTH/4) : 1;
    localparam int Y_BITS = $clog2(HEIGHT);
    logic [X_BITS-1:0] x;
    logic [Y_BITS-1:0] y;
    logic [1:0] plane;
    logic [17:0] row [WIDTH/4];
    logic [17:0] previous_row, current_row, horizontal;
    logic [9:0] rounded_a, rounded_b;
    logic stage_valid, stage_last, advance, accepted, last_x, last_y;

    localparam int FIFO_DEPTH = 1 << FIFO_LOG2;
    logic [16:0] queue [FIFO_DEPTH], read_word;
    logic [FIFO_LOG2-1:0] read_pos, write_pos;
    logic [FIFO_LOG2:0] queued;
    logic full, push, pop, word_valid, high_byte;
    assign full = queued == (FIFO_LOG2+1)'(FIFO_DEPTH);
    assign advance = !stage_valid || !full;
    assign in_ready = !rst && advance;
    assign accepted = in_valid && in_ready;
    assign last_x = x == X_BITS'(plane == 0 ? WIDTH/4-1 : WIDTH/8-1);
    assign last_y = y == Y_BITS'(plane == 0 ? HEIGHT-1 : HEIGHT/2-1);
    assign horizontal[8:0] = {1'b0,in_pixel[7:0]} + {1'b0,in_pixel[15:8]};
    assign horizontal[17:9] = {1'b0,in_pixel[23:16]} + {1'b0,in_pixel[31:24]};
    assign rounded_a = {1'b0,previous_row[8:0]} + {1'b0,current_row[8:0]} + 10'd2;
    assign rounded_b = {1'b0,previous_row[17:9]} + {1'b0,current_row[17:9]} + 10'd2;
    assign push = !rst && stage_valid && !full;
    assign pop = !rst && queued != 0 && (!word_valid || (out_ready && high_byte));
    assign out_valid = !rst && word_valid;
    assign out_pixel = high_byte ? read_word[15:8] : read_word[7:0];
    assign out_last = out_valid && high_byte && read_word[16];

    always_ff @(posedge clk) begin
        if (accepted) begin
            if (y[0]) begin
                previous_row <= row[x];
                current_row <= horizontal;
            end else row[x] <= horizontal;
        end
        if (push) queue[write_pos] <= {stage_last,rounded_b[9:2],rounded_a[9:2]};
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
            word_valid <= 0;
            high_byte <= 0;
        end else begin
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
                high_byte <= 0;
            end else if (out_valid && out_ready) begin
                word_valid <= !high_byte;
                high_byte <= !high_byte;
            end
            queued <= queued + (FIFO_LOG2+1)'(push) - (FIFO_LOG2+1)'(pop);
        end
    end
endmodule
