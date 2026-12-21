// Transpose normalized ProRes luma columns into eight-pixel raster words.
// Two 16-row groups can be owned concurrently. Chroma takes a separate path.
module prores_luma_column_raster #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160
) (
    input  logic clk, rst,
    input  logic in_valid,
    output logic in_ready,
    input  logic [11:0] in_x, in_y,
    input  logic [3:0] in_count,
    input  logic [63:0] in_data,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0][7:0] out_pixels,
    output logic out_last,
    output logic fault
);
    localparam int WORDS = WIDTH / 8;
    localparam int WORD_BITS = WORDS > 1 ? $clog2(WORDS) : 1;
    localparam int GROUPS = HEIGHT / 16;
    localparam int GROUP_BITS = GROUPS > 1 ? $clog2(GROUPS) : 1;
    localparam logic [WORD_BITS-1:0] LAST_WORD = WORD_BITS'(WORDS - 1);
    localparam logic [GROUP_BITS-1:0] LAST_GROUP = GROUP_BITS'(GROUPS - 1);
    localparam int BANK_DEPTH = 1 << (WORD_BITS + 2);
    typedef logic [WORD_BITS+1:0] bank_address_t;

    logic fill_slot, drain_slot;
    logic [1:0] full, frame_end;
    logic [GROUP_BITS-1:0] fill_group;
    logic [12:0] next_x [2];
    logic bottom_half, shape_ok, write_column, fill_complete;
    logic [WORD_BITS-1:0] drain_word;
    logic [3:0] drain_row;
    logic pending, pending_last, read_word, drain_complete;
    logic [2:0] byte_select;
    bank_address_t write_address, read_address;

    initial begin
        if (WIDTH < 16 || WIDTH > 4096 || WIDTH % 16 != 0 || HEIGHT < 16 || HEIGHT > 4096 || HEIGHT % 16 != 0)
            $fatal(1, "ProRes luma transpose needs a complete macroblock raster");
    end

    assign in_ready = !rst && !fault && !full[fill_slot];
    assign bottom_half = in_y[3];
    assign shape_ok = in_count == 8 && in_y[2:0] == 0 && in_y[11:4] == 8'(fill_group) &&
                      {1'b0, in_x} < 13'(WIDTH) && {1'b0, in_x} == next_x[bottom_half];
    assign write_column = in_ready && in_valid && shape_ok;
    assign fill_complete = write_column && in_x == 12'(WIDTH - 1) && next_x[!bottom_half] == 13'(WIDTH);
    assign write_address = {fill_slot, bottom_half, WORD_BITS'(in_x >> 3)};

    assign out_valid = !rst && pending;
    assign out_last = out_valid && pending_last;
    assign read_word = !rst && !fault && full[drain_slot] && (!pending || out_ready);
    assign drain_complete = read_word && drain_row == 4'd15 && drain_word == LAST_WORD;
    assign read_address = {drain_slot, drain_row[3], drain_word};

    for (genvar bank = 0; bank < 8; ++bank) begin : column_banks
        logic [63:0] memory [BANK_DEPTH];
        logic [63:0] read_column;
        always_ff @(posedge clk) begin
            if (write_column && in_x[2:0] == 3'(bank)) memory[write_address] <= in_data;
            if (read_word) read_column <= memory[read_address];
        end
        assign out_pixels[bank] = read_column[8*byte_select +: 8];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            fill_slot <= 0;
            drain_slot <= 0;
            full <= 0;
            fill_group <= 0;
            next_x[0] <= 0;
            next_x[1] <= 0;
            drain_word <= 0;
            drain_row <= 0;
            pending <= 0;
            fault <= 0;
        end else begin
            if (in_valid && in_ready && !shape_ok) fault <= 1;
            if (fill_complete) begin
                full[fill_slot] <= 1;
                frame_end[fill_slot] <= fill_group == LAST_GROUP;
                fill_slot <= !fill_slot;
                fill_group <= fill_group == LAST_GROUP ? '0 : fill_group + 1'b1;
                next_x[0] <= 0;
                next_x[1] <= 0;
            end else if (write_column) begin
                next_x[bottom_half] <= next_x[bottom_half] + 1'b1;
            end

            if (!pending || out_ready) pending <= read_word;
            if (read_word) begin
                byte_select <= drain_row[2:0];
                pending_last <= drain_complete && frame_end[drain_slot];
                drain_word <= drain_word == LAST_WORD ? '0 : drain_word + 1'b1;
                if (drain_word == LAST_WORD) drain_row <= drain_row + 1'b1;
                // The final read is now in the output register and can stall safely.
                if (drain_complete) begin
                    full[drain_slot] <= 0;
                    drain_slot <= !drain_slot;
                end
            end
        end
    end
endmodule
