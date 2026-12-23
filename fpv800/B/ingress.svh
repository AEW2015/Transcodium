    // One or more LPC7 sessions per native picture. A marker identifies key vs LAST.
    // Each 164-word record is source Y/U/V (96) then ordered LAST (68).
    // The spare transport tail is neutral and never enters the codec.
    typedef enum logic [3:0] {IDLE,HEADER,INPUT_FRAME,PADDING,DRAIN,FETCH,
        SHIFT_BYTE,SEND,FOOT_ID,FOOT_INFO} state_t;
    state_t state;
    logic [63:0] id;
    logic [19:0] total;
    logic [12:0] blk,blocks,written,segment_end;
    logic [2:0] segment;
    logic [4:0] beat;
    logic coding;
    wire compact = blocks > 1792;
    wire more = segment_end < blocks;
    logic [7:0] word_index;
    logic [4:0] sb_x_last,sb_y_last;
    logic [15:0] step_q12,budget;
    logic key,bad;
    wire run = !reset && !fault && !bad;
    assign error = bad || fault;
    assign frame_ready = run && state == IDLE;
    assign input_certified = state == DRAIN;
    assign {pilot_valid,pilot_last,pilot_byte,pilot_q,camera_ready,queued_words} = '0;
    assign {arvalid,araddr,arlen,arsize,arburst,rready} = '0;
    wire pixel_ready,invalid,complete,available,start,row_valid;
    wire [127:0] pixels,wr_data;
    wire [10:0] block_x,block_y;
    wire [1:0] plane;
    wire byte_valid,byte_last,byte_abort,wr_valid,rd_ready;
    wire [7:0] byte_data;
    logic high_half;
    wire lane_reset = !run || !coding;
    wire short_word = compact && beat == 16;
    wire wr_ready = out_ready && (high_half || short_word) && !lane_reset;
    wire source_word = word_index < 96;
    wire [1:0] pixel_plane = word_index < 64 ? 0 : word_index < 80 ? 1 : 2;
    // Assemble the ordered memory stream, one 128-bit beat every four input words.
    logic [95:0] partial;
    wire last_part = &word_index[1:0];
    wire rd_valid = state == INPUT_FRAME && !source_word && last_part && !key && host_valid;
    assign host_ready = run && (state == HEADER || state == PADDING ||
        (state == INPUT_FRAME && (source_word ? pixel_ready : (key || !last_part || rd_ready))));
    wire accept = host_valid && host_ready;
    strip_store source (
        .clk,.reset(lane_reset),.blocks,
        .pixel_valid(state==INPUT_FRAME && host_valid && source_word),
        .pixel_ready,.pixel_plane,.pixel_x({3'd0,word_index}),.pixel_y(blk[10:0]),.pixel_data(host_data),
        .invalid,.complete,.block_x,.block_y,.block_available(available),.release_strip(1'b0),
        .start,.plane,.row_valid,.pixels);
    fpv_last lane (
        .clk,.reset(lane_reset),.key,.coarse(1'b1),.sb_x_last,.sb_y_last,.step_q12,.budget,
        .rd_data({host_data,partial}),.rd_valid,.rd_ready,.wr_valid,.wr_data,.wr_ready,
        .pixels,.start,.row_valid,.plane,.block_x,.block_y,.available,
        .source_good(complete),.source_valid(state == DRAIN && !more),
        .byte_ready(1'b1),.byte_valid,.byte_last,.byte_abort,.byte_data);

    // A constant-size reference precedes a variable-length entropy tile.
    // The encoder cannot finish while replacement bytes are pending.
    (* syn_ramstyle="block_ram" *) logic [7:0] tile [0:8191];
    logic [13:0] len,ptr;
    logic [7:0] octet;
    logic [63:0] word_out;
    always_ff @(posedge clk) begin
        if (byte_valid && !lane_reset) tile[len[12:0]] <= byte_data;
        if (state == FETCH) octet <= tile[ptr[12:0]];
    end
    always_comb begin
        out_valid = wr_valid && !lane_reset;
        out_data = high_half ? wr_data[127:64] : wr_data[63:0];
        out_last = 0;
        out_key = key;
        case (state)
            SEND: begin out_valid = 1; out_data = word_out; end
            FOOT_ID: begin out_valid = 1; out_data = id; end
            FOOT_INFO: begin
                out_valid = 1;
                out_data = {32'h42383030,8'd160,4'b0,segment,key,2'b0,(more ? 14'd0 : len)};
                out_last = 1;
            end
            default: ;
        endcase
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            bad <= 0;
            high_half <= 0;
            key <= 1;
            coding <= 0;
            segment <= 0;
            beat <= 0;
        end else if (run) begin
            if (frame_ready && frame_valid) begin
                state <= HEADER;
                total <= 0;
                if (!coding) begin
                    blk <= 0;
                    written <= 0;
                    segment <= 0;
                    len <= 0;
                    id <= frame_id;
                end else if (id != frame_id) bad <= 1;
                word_index <= 0;
                high_half <= 0;

                if (frame_mode != 0 || capture_ticks != 0 || frame_id[63:61] != 0) bad <= 1;
                case (frame_id[60:56])
                    // CONFIG_TABLE
                    default: bad <= 1;
                endcase
            end
            if (accept) begin
                total <= total + 1'b1;
                if (host_last != (total == 20'd783359)) bad <= 1;
                case (state)
                    HEADER: begin
                        if ((host_data & 32'hf8fffffe) != 32'h30425046 ||
                            host_data[26:24] != segment || (coding && key != host_data[0]))
                            bad <= 1;
                        coding <= 1;
                        // The same lane continues its live tile across ordered DMA segments.
                        segment_end <= (blocks - blk) > 1920 ? blk + 13'd1920 : blocks;
                        key <= host_data[0];
                        state <= INPUT_FRAME;
                    end
                    INPUT_FRAME: begin
                        if (!source_word) partial <= {host_data,partial[95:32]};
                        if (word_index == 163) begin
                            word_index <= 0;
                            blk <= blk + 1'b1;
                            if (blk + 1'b1 == segment_end) state <= PADDING;
                        end else word_index <= word_index + 1'b1;
                    end
                    PADDING: begin
                        if (host_data != 32'h80808080) bad <= 1;
                        if (host_last) state <= DRAIN;
                    end
                    default: bad <= 1;
                endcase
            end
            if (!lane_reset) begin
                if (wr_valid && out_ready) begin
                    high_half <= !high_half && !short_word;
                    if (high_half || short_word) begin
                        beat <= beat == 16 ? 0 : beat + 1'b1;
                        if (beat == 16) written <= written + 1'b1;
                    end
                end
                if (state == DRAIN && more && written == segment_end)
                    state <= FOOT_ID;
                if (invalid || (byte_valid && (byte_abort || len >= 8192))) bad <= 1;
                if (byte_valid) begin
                    len <= len + 1'b1;
                    if (byte_last) begin
                        if (high_half || state != DRAIN) bad <= 1;
                        state <= FETCH; ptr <= 0; word_out <= 0; coding <= 0;
                    end
                end
            end
            case (state)
                FETCH: state <= SHIFT_BYTE;
                SHIFT_BYTE: begin
                    word_out[8*ptr[2:0]+:8] <= octet;
                    ptr <= ptr + 1'b1;
                    state <= (&ptr[2:0] || ptr + 1'b1 == len) ? SEND : FETCH;
                end
                SEND: if (out_ready) begin
                    state <= ptr == len ? FOOT_ID : FETCH;
                    word_out <= 0;
                end
                FOOT_ID: if (out_ready) state <= FOOT_INFO;
                FOOT_INFO: if (out_ready) begin
                    state <= IDLE;
                    if (more) segment <= segment + 1'b1;
                    else segment <= 0;
                end
                default: ;
            endcase
        end
    end
endmodule
