`timescale 1ns/1ps

// Buffer complete blocks for one tile. The producer sends 16 Y
// rows, eight Cb rows and eight Cr rows before publishing a block.
// Keep the current block until the tile retires its coefficient tokens.
module av1_tile_coeff_queue #(
    parameter int BLOCK_SLOTS = 2,
    localparam int POINTER_WIDTH = $clog2(BLOCK_SLOTS)
) (
    input logic clk, reset,
    input logic in_block_valid,
    output logic in_block_ready,
    input logic [10:0] in_block_x, in_block_y,
    input logic in_row_valid,
    output logic in_row_ready,
    input logic [287:0] in_row,
    input logic commit,

    output logic out_block_valid,
    input logic out_block_ready,
    output logic [10:0] out_block_x, out_block_y,
    output logic out_row_valid,
    input logic out_row_ready,
    output logic [287:0] out_row,
    input logic retire,
    output logic empty
);
    if (BLOCK_SLOTS < 2 || BLOCK_SLOTS > 16 || (BLOCK_SLOTS & (BLOCK_SLOTS-1)) != 0)
        initial $fatal(1, "Coefficient queue needs a power-of-two block count from 2 to 16");

    (* ram_style = "distributed" *) logic [69:0] rows [BLOCK_SLOTS*32];
    logic [69:0] packed_input, packed_result;
    for (genvar i=0; i<7; i++) begin
        assign packed_input[10*i+:10] = in_row[18*i+:10];
        assign out_row[18*i+:18] = {{8{packed_result[10*i+9]}},packed_result[10*i+:10]};
    end
    assign out_row[287:126] = 0;
    logic [21:0] position [BLOCK_SLOTS];
    logic [POINTER_WIDTH-1:0] head, tail;
    logic writing, write_complete, reading, read_complete;
    logic [POINTER_WIDTH:0] queued;
    logic [4:0] in_index, out_index;
    wire fetch_row = reading && !read_complete && (!out_row_valid || out_row_ready);

    assign in_block_ready = !reset && !writing && queued != (POINTER_WIDTH+1)'(BLOCK_SLOTS);
    assign in_row_ready = !reset && writing && !write_complete;
    assign out_block_valid = !reset && !reading && queued != 0;
    assign {out_block_x, out_block_y} = position[head];
    assign empty = queued == 0 && !writing;

    always_ff @(posedge clk) begin
        if (in_row_valid && in_row_ready) rows[{tail,in_index}] <= packed_input;
        if (fetch_row) packed_result <= rows[{head,out_index}];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            head <= 0;
            tail <= 0;
            queued <= 0;
            writing <= 0;
            write_complete <= 0;
            reading <= 0;
            read_complete <= 0;
            out_row_valid <= 0;
        end else begin
            case ({commit, retire})
                2'b10: queued <= queued + 1'b1;
                2'b01: queued <= queued - 1'b1;
                default: ;
            endcase
            if (in_block_valid && in_block_ready) begin
                position[tail] <= {in_block_x, in_block_y};
                writing <= 1;
                write_complete <= 0;
                in_index <= 0;
            end
            if (in_row_valid && in_row_ready) begin
                in_index <= in_index + 1'b1;
                if (&in_index) write_complete <= 1;
            end
            if (commit) begin
                tail <= tail + 1'b1;
                writing <= 0;
            end
            if (out_block_valid && out_block_ready) begin
                reading <= 1;
                read_complete <= 0;
                out_index <= 0;
            end
            if (out_row_ready) out_row_valid <= 0;
            if (fetch_row) begin
                out_row_valid <= 1;
                out_index <= out_index + 1'b1;
                if (&out_index) read_complete <= 1;
            end
            if (retire) begin
                head <= head + 1'b1;
                reading <= 0;
            end
        end
    end
endmodule
