// Byte-ordered AVC EBSP insertion, including zero history across token lanes.
// The held output register drives contiguous lanes, least-significant first.
module p4v2_avc_escape_pack4 (
    input  logic clk, reset,
    input  logic start_picture, flush_partial,
    input  logic raw_valid,
    output logic raw_ready,
    input  logic [31:0] raw_data,
    input  logic [2:0] raw_count,
    input  logic raw_escape, raw_last,
    output logic out_valid,
    input  logic out_ready,
    output logic [31:0] out_data,
    output logic [2:0] out_count,
    output logic out_last,
    output logic empty
);
    localparam int Depth = 12;
    logic [1:0] zeros, next_zeros;
    logic [47:0] expanded;
    logic [2:0] expanded_count;
    logic [8*Depth-1:0] queue, next_queue;
    logic [Depth-1:0] last, next_last;
    logic [3:0] used, retained, next_used;
    logic [2:0] pop_count;
    logic load_out;

    always_comb begin
        expanded = 0;
        expanded_count = 0;
        next_zeros = zeros;
        for (int lane = 0; lane < 4; lane++) begin
            if (lane < raw_count) begin
                if (raw_escape && next_zeros == 2 && raw_data[8*lane +: 8] < 4) begin
                    expanded[8*expanded_count +: 8] = 8'h03;
                    expanded_count = expanded_count + 1'b1;
                    next_zeros = 0;
                end
                expanded[8*expanded_count +: 8] = raw_data[8*lane +: 8];
                expanded_count = expanded_count + 1'b1;
                if (raw_data[8*lane +: 8] != 0) next_zeros = 0;
                else if (next_zeros != 2) next_zeros = next_zeros + 1'b1;
            end
        end
    end

    assign load_out = !out_valid || out_ready;
    assign pop_count = (!load_out || used == 0) ? 3'd0 : used >= 4 ? 3'd4 :
        ((|last) || flush_partial) ? used[2:0] : 3'd0;
    assign retained = used - {1'b0,pop_count};
    assign raw_ready = !reset && retained <= 4'(Depth - 6);
    assign empty = used == 0 && !out_valid;

    always_comb begin
        next_queue = pop_count != 0 ? (queue >> 32) : queue;
        next_last = pop_count != 0 ? (last >> 4) : last;
        next_used = retained;
        if (raw_valid && raw_ready) begin
            for (int lane = 0; lane < 6; lane++) begin
                if (lane < expanded_count) begin
                    next_queue[8*(int'(retained)+lane) +: 8] = expanded[8*lane +: 8];
                    next_last[int'(retained)+lane] = raw_last && lane + 1 == int'(expanded_count);
                end
            end
            next_used = retained + {1'b0,expanded_count};
        end
    end

    always_ff @(posedge clk) begin
        if (reset || start_picture) begin
            used <= 0;
            last <= 0;
            zeros <= 0;
            out_valid <= 0;
            out_count <= 0;
            out_last <= 0;
        end else begin
            queue <= next_queue;
            last <= next_last;
            used <= next_used;
            if (raw_valid && raw_ready)
                zeros <= next_zeros;
            if (load_out) begin
                out_valid <= pop_count != 0;
                out_data <= queue[31:0];
                out_count <= pop_count;
                out_last <= |last[3:0];
            end
        end
    end
endmodule
