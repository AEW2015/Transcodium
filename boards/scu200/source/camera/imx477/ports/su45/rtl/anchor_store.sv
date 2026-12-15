`timescale 1ns/1ps

// Save the intra predictor, constant reconstructed chroma, and the 28
// signed Q80 luma levels in the exact order needed by the next picture.
// No record alignment. Within each RAM word consume the least significant
// bits first. Only a key writes the RAM. An inter clear rewinds the reader.
module anchor_store #(
    parameter int WORDS = 22 * 2048
) (
    input  logic clk, reset, clear, key, save,
    input  logic [279:0] save_levels,
    input  logic [7:0] save_dc, save_u, save_v,
    output logic busy, overflow, valid,
    input  logic take,
    output logic [279:0] levels,
    output logic [7:0] dc, u, v
);
    // WORDS retains the original 16-bit units. Use both RAM parity bits
    // as data, with no change in which keyframes are accepted.
    localparam int BITS = WORDS * 16;
    localparam int DEPTH18 = (BITS + 17) / 18;
    localparam int END_BITS = BITS - (DEPTH18 - 1) * 18;
    localparam int AW = DEPTH18 > 1 ? $clog2(DEPTH18) : 1;
    localparam logic [AW:0] LIMIT = (AW+1)'(DEPTH18);
    localparam int BANKS = (DEPTH18+4095)/4096;
    localparam int BW = BANKS > 1 ? $clog2(BANKS) : 1;
    logic [17:0] bank_data [0:BANKS-1];
    logic [BW-1:0] selected_bank;
    logic [AW-1:0] write_addr;
    logic [17:0] write_data;
    logic pending_write;
    logic [AW:0] addr;
    logic [12:0] records, saved_records;
    logic [4:0] pos;
    logic [4:0] offset;
    logic [17:0] low, high;
    logic [1:0] primed;
    logic writing, tail;

    // Prefix k zeroes and a one for magnitudes of bit width k = 0..5.
    // For k>0 follow with the sign and k-1 low magnitude bits.
    // Six zeroes escape to the signed 10-bit literal. Maximum 16 bits.
    wire sign_bit = levels[9];
    wire [9:0] mag = sign_bit ? -levels[9:0] : levels[9:0];
    logic [15:0] code;
    logic [4:0] length;
    always_comb begin
        if (pos == 0) begin code = {v,u}; length = 16; end
        else if (pos == 1) begin code = {8'b0,dc}; length = 8; end
        else if (mag >= 32) begin code = {levels[9:0],6'b0}; length = 16; end
        else if (mag >= 16) begin code = {5'b0,mag[3:0],sign_bit,6'b100000}; length = 11; end
        else if (mag >=  8) begin code = {7'b0,mag[2:0],sign_bit,5'b10000}; length = 9; end
        else if (mag >=  4) begin code = {9'b0,mag[1:0],sign_bit,4'b1000}; length = 7; end
        else if (mag >=  2) begin code = {11'b0,mag[0],sign_bit,3'b100}; length = 5; end
        else if (mag ==  1) begin code = {13'b0,sign_bit,2'b10}; length = 3; end
        else begin code = 1; length = 1; end
    end
    wire [5:0] appended = {1'b0,offset} + {1'b0,length};
    wire emit_word = appended >= 18;
    wire [4:0] remainder = emit_word ? 5'(appended - 6'd18) : appended[4:0];
    wire [35:0] packed_word = {18'b0,low} | ({20'b0,code} << offset);
    // An append may end 33 bits into the concatenated pair. At 88 KiB
    // only 14 bits of the last word are usable, so check both addresses.
    wire too_large = addr >= LIMIT ||
                     (addr == LIMIT-1'b1 && appended > 6'(END_BITS)) ||
                     (addr == LIMIT-2 && appended > 6'(END_BITS+18));
    wire conflict = save && (writing || tail || pending_write);
    assign busy = !reset && key && !overflow && (save || writing || tail || pending_write);

    // Two words supply an unaligned 16-bit lookahead. Refill high on
    // the same edge that shifts it into low. No speculation past RAM.
    wire [15:0] bits = 16'({high,low} >> offset);
    logic [4:0] consumed;
    logic [9:0] magnitude;
    logic negative;
    always_comb begin
        consumed = 16;
        magnitude = bits[15:6];
        negative = 0;
        if (pos == 1) consumed = 8;
        else if (pos >= 2) begin
            casez (bits[5:0])
                6'b?????1: begin consumed = 1; magnitude = 0; end
                6'b????10: begin consumed = 3; magnitude = 1; negative = bits[2]; end
                6'b???100: begin consumed = 5; magnitude = {9'd1,bits[4]}; negative = bits[3]; end
                6'b??1000: begin consumed = 7; magnitude = {8'd1,bits[6:5]}; negative = bits[4]; end
                6'b?10000: begin consumed = 9; magnitude = {7'd1,bits[8:6]}; negative = bits[5]; end
                6'b100000: begin consumed = 11; magnitude = {6'd1,bits[10:7]}; negative = bits[6]; end
                default: ; // literal already includes its sign
            endcase
        end
    end
    wire [9:0] decoded = negative ? -magnitude : magnitude;
    wire [5:0] advanced = {1'b0,offset} + {1'b0,consumed};
    wire refill = advanced >= 18;
    wire fetching = !key && !valid && records < saved_records;
    wire read_word = fetching && (primed != 3 || refill) && addr < LIMIT;
    wire write_word = key && !overflow && !conflict &&
                      (tail || (writing && !too_large && emit_word));

    // A monolithic 44K x 16 RAM grew from 22 to 32 RAMB36 during
    // Vivado timing optimization. Keep each bank at most two RAMB36
    // and register both the write path and the selected read word.
    always_ff @(posedge clk) begin
        pending_write <= !reset && !clear && write_word;
        write_data <= tail ? low : packed_word[17:0];
        write_addr <= addr[AW-1:0];
        if (read_word) selected_bank <= BW'(addr >> 12);
    end
    for (genvar b=0; b<BANKS; b++) begin : banks
        localparam int DEPTH = DEPTH18-4096*b < 4096 ? DEPTH18-4096*b : 4096;
        localparam int A = DEPTH > 1 ? $clog2(DEPTH) : 1;
        (* ram_style = "block" *) logic [17:0] memory [0:DEPTH-1];
        always_ff @(posedge clk) begin
            if (pending_write && BW'(write_addr >> 12) == BW'(b))
                memory[write_addr[A-1:0]] <= write_data;
            if (read_word) bank_data[b] <= memory[addr[A-1:0]];
        end
    end

    always_ff @(posedge clk) begin
        if (reset || clear) begin
            // The caller waits for !busy before publishing a good key.
            // A rejected or overflowing key must be followed by another key.
            if (reset) saved_records <= 0;
            else if (key) saved_records <= (overflow || busy) ? 0 : records;
            addr <= 0;
            records <= 0;
            pos <= 0;
            offset <= 0;
            low <= 0;
            primed <= 0;
            writing <= 0;
            tail <= 0;
            overflow <= 0;
            valid <= 0;
        end else if (key) begin
            if (conflict || (writing && too_large)) begin
                overflow <= 1;
                writing <= 0;
                tail <= 0;
            end else if (save && !overflow) begin
                levels <= save_levels;
                {dc,u,v} <= {save_dc,save_u,save_v};
                writing <= 1;
                pos <= 0;
            end else if (writing) begin
                if (pos >= 2) levels <= {10'b0,levels[279:10]};
                if (emit_word) addr <= addr + 1'b1;
                low <= emit_word ? packed_word[35:18] : packed_word[17:0];
                offset <= remainder;
                pos <= pos + 1'b1;
                if (pos == 29) begin
                    records <= records + 1'b1;
                    writing <= 0;
                    // Commit the partial word without advancing. The next
                    // record appends to this same word using low and offset.
                    tail <= remainder != 0;
                end
            end else tail <= 0;
        end else if (fetching) begin
            if (read_word) addr <= addr + 1'b1;
            if (primed != 3) begin
                primed <= primed + 1'b1;
                high <= bank_data[selected_bank];
                if (primed == 2) low <= high;
            end else begin
                if (refill) begin
                    high <= bank_data[selected_bank];
                    low <= high;
                end
                offset <= refill ? 5'(advanced - 6'd18) : advanced[4:0];
                if (pos == 0) {v,u} <= bits;
                else if (pos == 1) dc <= bits[7:0];
                else levels <= {decoded,levels[279:10]};
                pos <= pos + 1'b1;
                if (pos == 29) valid <= 1;
            end
        end else if (valid && take) begin
            valid <= 0;
            pos <= 0;
            records <= records + 1'b1;
        end
    end
endmodule
