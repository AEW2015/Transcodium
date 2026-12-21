// Convert four horizontally adjacent luma samples from the Q8 scaler into
// four vertical bytes for the unchanged Bank 2B surface writer.
module q8_luma_raster_columns (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [31:0] in_pixels,
    input logic in_first, in_last,
    output logic out_valid,
    input logic out_ready,
    output logic [23:0] out_offset,
    output logic [2:0] out_row,
    output logic [31:0] out_data,
    output logic out_last, fault,
    output logic [1:0] slots_occupied
);
    localparam int WIDTH = 1920, HEIGHT = 1080, ROW_WORDS = WIDTH / 4;
    localparam int LAST_GROUP_BYTES = (HEIGHT - 4) * WIDTH;
    localparam logic [8:0] LAST_WORD = 9'(ROW_WORDS - 1);

    logic fill_slot, drain_slot, fill_row_group;
    logic [1:0] full, frame_end, alternate_row;
    logic [23:0] group_base, slot_base [2];
    logic [8:0] fill_word;
    logic [1:0] fill_row;
    logic group_last, expected_first, expected_last, input_shape, write_word, fill_complete;
    logic [10:0] drain_x;
    logic pending, pending_last, read_word, drain_complete;
    logic [1:0] byte_select;
    logic [9:0] write_address, read_address;

    assign in_ready = !rst && !fault && !full[fill_slot];
    assign group_last = group_base == 24'(LAST_GROUP_BYTES);
    assign expected_first = group_base == 0 && fill_row == 0 && fill_word == 0;
    assign expected_last = group_last && fill_row == 3 && fill_word == LAST_WORD;
    assign input_shape = in_first == expected_first && in_last == expected_last;
    assign write_word = in_valid && in_ready && input_shape;
    assign fill_complete = write_word && fill_row == 3 && fill_word == LAST_WORD;
    assign write_address = {fill_slot, fill_word};

    assign out_valid = !rst && pending;
    assign out_last = out_valid && pending_last;
    assign read_word = !rst && !fault && full[drain_slot] && (!pending || out_ready);
    assign drain_complete = read_word && drain_x == 11'(WIDTH - 1);
    assign read_address = {drain_slot, drain_x[10:2]};
    assign slots_occupied = 2'($countones(full)) + 2'(fill_row != 0 || fill_word != 0);

    for (genvar row = 0; row < 4; ++row) begin : row_banks
        logic [31:0] memory [1024];
        logic [31:0] read_pixels;
        always_ff @(posedge clk) begin
            if (write_word && fill_row == 2'(row)) memory[write_address] <= in_pixels;
            if (read_word) read_pixels <= memory[read_address];
        end
        assign out_data[8*row +: 8] = read_pixels[8*byte_select +: 8];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            fill_slot <= 0;
            drain_slot <= 0;
            fill_row_group <= 0;
            full <= 0;
            group_base <= 0;
            fill_row <= 0;
            fill_word <= 0;
            drain_x <= 0;
            pending <= 0;
            fault <= 0;
        end else begin
            if (in_valid && in_ready && !input_shape) fault <= 1;
            if (write_word) begin
                fill_word <= fill_word == LAST_WORD ? '0 : fill_word + 1'b1;
                if (fill_word == LAST_WORD) fill_row <= fill_row + 1'b1;
            end
            if (fill_complete) begin
                full[fill_slot] <= 1;
                slot_base[fill_slot] <= group_base;
                frame_end[fill_slot] <= group_last;
                alternate_row[fill_slot] <= fill_row_group;
                fill_slot <= !fill_slot;
                fill_row_group <= group_last ? 1'b0 : !fill_row_group;
                group_base <= group_last ? '0 : group_base + 24'(4 * WIDTH);
            end
            if (!pending || out_ready) pending <= read_word;
            if (read_word) begin
                byte_select <= drain_x[1:0];
                out_offset <= slot_base[drain_slot] + {13'd0, drain_x};
                out_row <= {alternate_row[drain_slot], 2'b00};
                pending_last <= drain_complete && frame_end[drain_slot];
                drain_x <= drain_complete ? '0 : drain_x + 1'b1;
                if (drain_complete) begin
                    full[drain_slot] <= 0;
                    drain_slot <= !drain_slot;
                end
            end
        end
    end
endmodule
