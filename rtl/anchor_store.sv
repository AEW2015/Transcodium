`timescale 1ns/1ps

// Save the intra predictor, constant reconstructed chroma, and the 36
// signed Q80 luma levels in the exact order needed by the next picture.
// No record alignment. Within each RAM word consume the least significant
// bits first. Only a key writes the RAM. An inter clear rewinds the reader.
module anchor_store #(
    parameter int WORDS = 28 * 2048
) (
    input  logic clk, reset, clear, key, save,
    input  logic [359:0] save_levels,
    input  logic [7:0] save_dc, save_u, save_v,
    output logic busy, overflow, valid,
    input  logic take,
    output logic [359:0] levels,
    output logic [7:0] dc, u, v
);
    // Two sequential 16-bit words share one 32-bit LRAM row.
    // Only keyframes write. Rewriting the odd half always uses the
    // preceding even word, including tail flushes at record boundaries.
    localparam int AW = 16;
    localparam logic [AW:0] LIMIT = 17'(WORDS);
    logic [15:0] even_word;
    logic [31:0] data0,data1;
    logic odd,bank;
    wire [31:0] pair_data = bank ? data1 : data0;
    wire [15:0] read_data = odd ? pair_data[31:16] : pair_data[15:0];
    logic [AW-1:0] write_addr;
    logic [15:0] write_data;
    logic pending_write;
    logic [AW:0] addr;
    logic [12:0] records, saved_records;
    logic [5:0] pos;
    logic [4:0] offset;
    logic [15:0] low, high;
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
    wire emit_word = appended >= 16;
    wire [4:0] remainder = emit_word ? 5'(appended - 6'd16) : appended[4:0];
    wire [31:0] packed_word = {16'b0,low} | ({16'b0,code} << offset);
    wire too_large = addr >= LIMIT || (addr == LIMIT-1'b1 && appended > 16);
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
    wire refill = advanced >= 16;
    wire fetching = !key && !valid && records < saved_records;
    wire read_word = fetching && (primed != 3 || refill) && addr < LIMIT;
    wire write_word = key && !overflow && !conflict &&
                      (tail || (writing && !too_large && emit_word));

    // Reads only access committed rows. Ignore the unused upper
    // half of a final even word. The logical limit stays at 112 KiB.
    logic [31:0] memory0 [0:16383];
    logic [31:0] memory1 [0:16383];
    wire [31:0] wr_pair = {write_data,write_addr[0] ? even_word : write_data};
    always_ff @(posedge clk) begin
        pending_write <= !reset && !clear && write_word;
        write_data <= tail ? low : packed_word[15:0];
        write_addr <= addr[15:0];
        if (pending_write && !write_addr[0]) even_word <= write_data;
        if (pending_write && !write_addr[15]) memory0[write_addr[14:1]] <= wr_pair;
        if (pending_write && write_addr[15]) memory1[write_addr[14:1]] <= wr_pair;
        if (read_word) begin
            data0 <= memory0[addr[14:1]];
            data1 <= memory1[addr[14:1]];
            odd <= addr[0];
            bank <= addr[15];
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
                if (pos >= 2) levels <= {10'b0,levels[359:10]};
                if (emit_word) addr <= addr + 1'b1;
                low <= emit_word ? packed_word[31:16] : packed_word[15:0];
                offset <= remainder;
                pos <= pos + 1'b1;
                if (pos == 37) begin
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
                high <= read_data;
                if (primed == 2) low <= high;
            end else begin
                if (refill) begin
                    high <= read_data;
                    low <= high;
                end
                offset <= refill ? 5'(advanced - 6'd16) : advanced[4:0];
                if (pos == 0) {v,u} <= bits;
                else if (pos == 1) dc <= bits[7:0];
                else levels <= {decoded,levels[359:10]};
                pos <= pos + 1'b1;
                if (pos == 37) valid <= 1;
            end
        end else if (valid && take) begin
            valid <= 0;
            pos <= 0;
            records <= records + 1'b1;
        end
    end
endmodule
