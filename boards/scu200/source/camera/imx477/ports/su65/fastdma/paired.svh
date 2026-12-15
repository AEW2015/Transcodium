    typedef enum logic [2:0] {ENCODED, WAIT_PICTURE, RAW, FOOTER, RETIRE, DRAIN} state_t;
    state_t state;
    logic [31:0] encoded_bytes;
    logic [63:0] frame_id, capture_ticks;
    logic key;
    logic [2:0] footer_index;
    wire [511:0] footer_v3 = {64'd0, 16'd0, 16'(HEIGHT), 16'(VISIBLE_HEIGHT), 16'(WIDTH),
                              32'(RAW_BYTES), encoded_bytes, 16'd64, 16'd3, 32'h33525043,
                              96'd0, 32'd187500000, capture_ticks, frame_id};

    // Source and pitch are 128-byte aligned. Each row starts there and
    // ends with a complete 32-byte beat. U and V are contiguous surfaces
    // of identical pitch and are walked as one group of HEIGHT rows.
    localparam int Y_BEATS = WIDTH / 32, C_BEATS = WIDTH / 64;
    localparam int ROW_BITS = $clog2(HEIGHT + 1);
    localparam int BEAT_BITS = $clog2(Y_BEATS + 1);
    initial if (WIDTH < 64 || WIDTH % 64 != 0 || HEIGHT < 2 || HEIGHT % 2 != 0 ||
                Y_PITCH < WIDTH || C_PITCH < WIDTH/2 || Y_PITCH % 128 != 0 || C_PITCH % 128 != 0)
        $fatal(1, "Invalid wide paired source geometry");
    logic [ROW_BITS-1:0] rows;
    logic [BEAT_BITS-1:0] beats;
    logic chroma, all_issued, all_received;
    logic [63:5] address;
    logic [2:0] outstanding;
    logic held;
    logic [1:0] req_head, req_tail, receive_index;
    logic [1:0] last_beat [0:3];
    wire [2:0] burst = beats >= 4 ? 3'd4 : 3'(beats);
    wire row_end = beats <= 4;
    wire [63:5] advance = 59'(burst) + (row_end ?
        (chroma ? 59'((C_PITCH-WIDTH/2)/32) : 59'((Y_PITCH-WIDTH)/32)) : 59'd0);
    wire issue = arvalid && arready;
    wire receive = rvalid && rready;
    wire retire_read = receive && rlast;

    // A small FIFO absorbs an LPDDR return burst even while the CDC
    // stalls. The read mux presents the same 64-bit slice through stalls.
    (* ram_style = "distributed" *) logic [255:0] words [0:15];
    logic [3:0] head, tail;
    logic [4:0] count;
    logic [1:0] lane;
    wire [255:0] current = words[head];
    wire [63:0] raw_word = current[64*lane+:64];
    wire send = byte_valid && byte_ready;
    wire pop = state == RAW && send && lane == 3;
    wire draining = abort || state == DRAIN || error;
    assign read_owner = state == RAW || state == DRAIN;
    assign arvalid = !reset && (held || (state == RAW && !draining && !all_issued && outstanding < 4));
    assign araddr = {address,5'd0};
    assign arlen = 8'(burst) - 1'b1;
    assign rready = !reset && read_owner && outstanding != 0 && (draining || count < 16);
    assign read_idle = outstanding == 0 && !arvalid;
    assign encoded_ready = !reset && !draining && state == ENCODED && byte_ready;
    assign byte_valid = !reset && !draining && ((state == ENCODED && encoded_valid) ||
                        (state == RAW && count != 0) || state == FOOTER);
    assign byte_data = state == ENCODED ? {4'd1,56'd0,encoded_data} :
                       {4'd8,state == RAW ? raw_word : footer_v3[64*footer_index+:64]};
    assign byte_last = state == FOOTER && footer_index == 7;
    assign byte_key = state == ENCODED ? encoded_key : key;
    assign picture_ready = !reset && !draining && state == RETIRE;
    assign capture_retire = picture_ready && picture_valid;

    // AXI responses are ordered with one implicit ID. The expected length
    // travels separately from RLAST, including the short chroma row tail.
    // A soft abort preserves any advertised AR and drains accepted reads.
    always_ff @(posedge clk) begin
        if (reset) begin
            outstanding <= 0;
            req_head <= 0;
            req_tail <= 0;
            receive_index <= 0;
            held <= 0;
        end else begin
            held <= arvalid && !arready;
            case ({issue,retire_read})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            if (issue) begin
                last_beat[req_tail] <= arlen[1:0];
                req_tail <= req_tail + 1'b1;
            end
            if (receive) begin
                receive_index <= rlast ? 0 : receive_index + 1'b1;
                if (rlast) req_head <= req_head + 1'b1;
            end
        end
    end
    always_ff @(posedge clk) begin
        if (receive && !draining) words[tail] <= rdata;
        if (reset || draining || state != RAW) begin
            head <= 0;
            tail <= 0;
            lane <= 0;
            count <= 0;
        end else begin
            if (receive) tail <= tail + 1'b1;
            if (send) lane <= lane + 1'b1;
            if (pop) head <= head + 1'b1;
            case ({receive,pop})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: ;
            endcase
        end
    end
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= ENCODED;
            encoded_bytes <= 0;
            error <= 0;
        end else if (draining) begin
            state <= read_idle ? ENCODED : DRAIN;
            if (abort) error <= 0;
            encoded_bytes <= 0;
        end else begin
            case (state)
                ENCODED: if (send) begin
                    encoded_bytes <= encoded_bytes + 1'b1;
                    key <= encoded_key;
                    if (encoded_last) state <= WAIT_PICTURE;
                end
                WAIT_PICTURE: if (picture_valid) begin
                    if (!picture_good || picture_base[6:0] != 0) error <= 1;
                    else begin
                        address <= picture_base[63:5];
                        frame_id <= picture_frame_id;
                        capture_ticks <= picture_capture_ticks;
                        rows <= ROW_BITS'(HEIGHT);
                        beats <= BEAT_BITS'(Y_BEATS);
                        chroma <= 0;
                        all_issued <= 0;
                        all_received <= 0;
                        state <= RAW;
                    end
                end
                RAW: begin
                    if (issue) begin
                        address <= address + advance;
                        if (row_end) begin
                            beats <= chroma || rows == 1 ? BEAT_BITS'(C_BEATS) : BEAT_BITS'(Y_BEATS);
                            rows <= rows == 1 ? ROW_BITS'(HEIGHT) : rows - 1'b1;
                            if (rows == 1) begin
                                chroma <= 1;
                                all_issued <= chroma;
                            end
                        end else beats <= beats - BEAT_BITS'(4);
                    end
                    if (receive) begin
                        if (rresp != 0 || rlast != (receive_index == last_beat[req_head])) error <= 1;
                        if (rlast && all_issued && outstanding == 1) all_received <= 1;
                    end
                    if (pop && count == 1 && all_received) begin
                        state <= FOOTER;
                        footer_index <= 0;
                    end
                end
                FOOTER: if (send) begin
                    if (byte_last) state <= RETIRE;
                    else footer_index <= footer_index + 1'b1;
                end
                RETIRE: if (picture_valid) begin
                    encoded_bytes <= 0;
                    state <= ENCODED;
                end
                default: state <= ENCODED;
            endcase
        end
    end
endmodule
