    // Each AXI-stream transfer carries one byte of AV1 or eight bytes
    // of I420/footer. A short prefix can put every subsequent 64-bit
    // chunk at an arbitrary byte offset. Preserve the high 0..7 bytes
    // for the next word and explicitly zero-fill the final PCIe line.
    logic [255:0] payload, assembled;
    logic [63:0] carry_bytes;
    logic [2:0] offset;
    logic [1:0] lane;
    logic [5:0] line_bytes;
    logic end_seen, overflow, line_valid, line_last, frame_end, first_byte;
    logic padding, bad_line;
    wire take_line = line_valid && (phase == FILL || phase == DISCARD);
    wire line_room = !line_valid || take_line;
    wire in_frame = phase == FILL || phase == HEAD || phase == TAIL || phase == DISCARD;
    wire packing = !stopping && in_frame && !bad_line;
    assign av1_ready = packing && !frame_end && line_room;
    wire accept_byte = av1_valid && av1_ready;
    wire legal_width = av1_data[67:64] == 1 || av1_data[67:64] == 8;
    wire [63:0] incoming = av1_data[67:64] == 1 ? {56'd0,av1_data[7:0]} : av1_data[63:0];
    wire [3:0] combined = {1'b0,offset} + av1_data[67:64];
    wire [127:0] aligned = ({64'd0,incoming} << {offset,3'b000}) | {64'd0,carry_bytes};
    wire pad_word = packing && line_room && padding;
    wire write_word = pad_word || (accept_byte && legal_width && combined[3]);
    wire [63:0] word_data = pad_word ? carry_bytes : aligned[63:0];
    wire final_word = pad_word || (av1_last && combined == 8);
    wire [5:0] line_count = line_last ? line_bytes : 6'd32;

    always_ff @(posedge clk) begin
        if (reset || stopping || phase == IDLE) begin
            first_byte <= 1;
            frame_end <= 0;
            padding <= 0;
            line_valid <= 0;
            bad_line <= 0;
            offset <= 0;
            lane <= 0;
            carry_bytes <= 0;
        end else begin
            if (take_line) line_valid <= 0;
            if (accept_byte) begin
                first_byte <= 0;
                if (!legal_width) bad_line <= 1;
                offset <= combined[2:0];
                carry_bytes <= combined[3] ? aligned[127:64] : aligned[63:0];
                if (av1_last) begin
                    frame_end <= 1;
                    padding <= !(lane == 3 && combined == 8);
                    // A terminal beat can span the line boundary. Report
                    // the logical count in its final line, from 1 to 32.
                    line_bytes <= lane == 3 && combined > 8 ?
                                  {3'd0,combined[2:0]} : {1'b0,lane,3'b0} + 6'(combined);
                end
            end
            if (pad_word) begin
                carry_bytes <= 0;
                if (lane == 3) padding <= 0;
            end
            if (write_word) begin
                assembled <= {word_data, assembled[255:64]};
                lane <= lane + 1'b1;
                if (lane == 3) begin
                    line_valid <= 1;
                    line_last <= final_word;
                end
            end
        end
    end
