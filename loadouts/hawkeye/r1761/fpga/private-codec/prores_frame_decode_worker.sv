// One complete progressive UHD icpf packet in a read-only memory aperture.
// Read replies place the lowest-addressed byte in bits [7:0]. One transaction is
// outstanding. The consumer keeps all pixels provisional until done_status=0.
// The serial mode preserves the first full-frame comparison. The overlapping
// mode issues the next component on bounded decoder credit after the last
// compressed word, and reads up to eight bytes per payload transaction.
module p4v2_prores_frame_decode_worker #(
    parameter bit OVERLAP = 1'b0,
    parameter int WORKER_INDEX = -1,
    parameter int WORKERS = 4
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input  logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
    output logic [7:0] mem_req_span,
    input  logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input  logic [63:0] mem_rsp_data,
    input  logic mem_rsp_error,

    output logic pixel_valid,
    input  logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [11:0] pixel_x, pixel_y,
    output logic [79:0] pixels,
    output logic [15:0] pixel_slice,
    output logic pixel_slice_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [4:0] done_status
);
    localparam logic [3:0] MAX_PAYLOAD_READ = OVERLAP ? 4'd8 : 4'd4;
    typedef enum logic [3:0] {
        IDLE, WAIT_SLICE, MATRIX_Y, MATRIX_C, START_PLANE, FEED_PLANE,
        WAIT_PLANE, ABORT, COMPLETE
    } state_t;
    state_t state;

    logic path_rst, pending_read, parser_owns_read, choose_parser, read_accepted;
    logic request_held, held_is_parser, request_is_parser, candidate_valid;
    logic [23:0] held_offset, candidate_offset;
    // Valid only for a checked slice. The two-byte size includes the
    // slice header, so the sum of Y/Cb/Cr payload lengths fits in 16 bits.
    logic [15:0] payload_left;
    logic [7:0] held_span;
    wire [7:0] candidate_span = state==FEED_PLANE && !(|payload_left[15:8])
                              ? payload_left[7:0] : 8'hff;
    assign mem_req_span = request_held ? held_span : candidate_span;
    logic [3:0] held_bytes, candidate_bytes;
    logic parser_start_ready, parser_req_valid, parser_req_ready, parser_rsp_ready;
    logic [23:0] parser_req_offset;
    logic [3:0] parser_req_bytes, parser_status;
    logic parser_done, parser_done_ready, picture_complete;
    logic slice_valid, slice_ready, slice_owned;
    logic [7:0] slice_mbx, slice_mby, slice_quant, matrix_y, matrix_c;
    logic [3:0] slice_mbs;
    logic [23:0] slice_y_offset, slice_cb_offset, slice_cr_offset;
    logic [15:0] slice_y_bytes, slice_cb_bytes, slice_cr_bytes;

    logic matrix_valid;
    logic [7:0] matrix_y_addr, matrix_c_addr;
    logic [2:0] matrix_word, log2_blocks;
    logic [1:0] log2_mbs;
    logic [7:0] mbx, mby, output_mbx, output_mby, quant;
    logic [1:0] input_plane;
    logic [23:0] offset [3];
    logic [15:0] length [3];
    logic [23:0] read_offset;
    logic [15:0] bytes_remaining;
    logic [3:0] read_length, buffered_bytes;
    logic word_valid, word_last, plane_start_ready, plane_input_ready;
    logic [2:0] word_length;
    logic [31:0] word;
    logic [63:0] word_buffer;
    // Only in-plane payload replies enter this small queue. A pending
    // request reserves space until its response arrives. The parser keeps
    // its original single owner and can run once Cr has all its bytes.
    (* ramstyle = "MLAB" *) logic [67:0] ahead_queue [0:15];
    logic [3:0] ahead_write, ahead_read;
    logic [4:0] ahead_used;
    wire ahead_valid = ahead_used != 0;
    wire ahead_full = ahead_used[4];
    wire [63:0] ahead_data = ahead_queue[ahead_read][63:0];
    wire [3:0] ahead_bytes = ahead_queue[ahead_read][67:64];
    logic plane_done, plane_done_ready, plane_pixel_valid, plane_pixel_last, plane_running, frame_active;
    logic [2:0] plane_status, col;
    logic [4:0] block_number;
    logic plane_start, meta_push, meta_pop, last_input_accepted;
    logic output_valid, output_advance, plane_has_destination;
    logic [1:0] decoded_plane;
    logic [11:0] decoded_x, decoded_y;
    logic [79:0] decoded_pixels;
    logic [3:0] meta_write, meta_read;
    logic [4:0] meta_used;
    logic [33:0] metadata [16];
    logic [15:0] next_slice, slice_index, output_slice;

    assign path_rst = rst || state == ABORT;
    assign start_ready = !rst && state == IDLE && parser_start_ready;
    // While consuming Cr, walk only the already cached unowned sizes.
    // Keep all owned tuples parked until their worker can accept them.
    wire cr_tail = OVERLAP && input_plane == 2 && plane_running;
    assign slice_ready = !rst && (state == WAIT_SLICE || (cr_tail && !slice_owned));
    assign done_valid = !rst && state == COMPLETE;
    assign frame_active = !rst && state != IDLE && state != ABORT && state != COMPLETE;
    // Report a lookahead failure only after the current plane's input.
    assign parser_done_ready = frame_active && !cr_tail;
    assign plane_done_ready = (OVERLAP ? frame_active : plane_running) && meta_used != 0;
    assign plane_start = state == START_PLANE && meta_used != 5'd16;
    assign meta_push = plane_start && plane_start_ready;
    assign meta_pop = plane_done && plane_done_ready;

    // WAIT_PLANE follows receipt of the final payload bytes. These
    // buffered bytes require no more cache accesses, including on stalls.
    assign choose_parser = state == WAIT_SLICE ||
                           (OVERLAP && input_plane == 2 && state == WAIT_PLANE);
    assign candidate_valid = choose_parser ? parser_req_valid :
                             (state == MATRIX_Y || state == MATRIX_C ||
                              (state == FEED_PLANE && (OVERLAP ? !ahead_full : !word_valid)));
    assign mem_req_valid = !rst && !pending_read && (request_held || candidate_valid);
    assign request_is_parser = request_held ? held_is_parser : choose_parser;
    assign mem_req_offset = request_held ? held_offset : candidate_offset;
    assign mem_req_bytes = request_held ? held_bytes : candidate_bytes;
    assign parser_req_ready = request_is_parser && mem_req_valid && mem_req_ready;
    // A prior plane can fail with a parser request held or in flight.
    // Its parser is now reset. Drain that one response before reporting.
    assign mem_rsp_ready = !rst && pending_read &&
                           (!parser_owns_read || parser_rsp_ready || state == ABORT);
    assign read_accepted = mem_rsp_valid && mem_rsp_ready;
    assign read_length = bytes_remaining < {12'd0, MAX_PAYLOAD_READ} ?
                         bytes_remaining[3:0] : MAX_PAYLOAD_READ;
    assign word_valid = buffered_bytes != 0;
    assign word_length = buffered_bytes < 4'd4 ? buffered_bytes[2:0] : 3'd4;
    assign word = {word_buffer[7:0], word_buffer[15:8], word_buffer[23:16], word_buffer[31:24]};
    assign word_last = bytes_remaining == 0 && !ahead_valid && buffered_bytes <= 4'd4;
    assign last_input_accepted = plane_running && word_valid && plane_input_ready && word_last;
    always_comb begin
        candidate_bytes = choose_parser ? parser_req_bytes : read_length;
        candidate_offset = choose_parser ? parser_req_offset : read_offset;
        if (state == MATRIX_Y || state == MATRIX_C) begin
            candidate_offset = {16'd0, (state == MATRIX_Y ? matrix_y_addr : matrix_c_addr)}
                             + {18'd0, matrix_word, 3'd0};
            candidate_bytes = 4'd8;
        end
    end

    p4v2_prores_uhd_parser #(.WORKERS(WORKERS),.WORKER_INDEX(WORKER_INDEX)) parser (
        .clk, .rst(path_rst), .start_valid(start_valid && start_ready), .start_ready(parser_start_ready),
        .frame_bytes, .mem_req_valid(parser_req_valid), .mem_req_ready(parser_req_ready),
        .mem_req_offset(parser_req_offset), .mem_req_bytes(parser_req_bytes),
        .mem_rsp_valid(pending_read && parser_owns_read && mem_rsp_valid),
        .mem_rsp_ready(parser_rsp_ready), .mem_rsp_data, .mem_rsp_error,
        .slice_valid, .slice_owned, .slice_ready, .slice_mb_x(slice_mbx), .slice_mb_y(slice_mby),
        .slice_macroblocks(slice_mbs), .slice_record_quant(slice_quant),
        .slice_y_offset, .slice_cb_offset, .slice_cr_offset,
        .slice_y_bytes, .slice_cb_bytes, .slice_cr_bytes,
        .luma_matrix_offset(matrix_y), .chroma_matrix_offset(matrix_c),
        .done_valid(parser_done), .done_ready(parser_done_ready), .done_status(parser_status)
    );

    always_comb begin
        case (slice_mbs)
            4'd1: log2_mbs = 0;
            4'd2: log2_mbs = 1;
            4'd4: log2_mbs = 2;
            default: log2_mbs = 3;
        endcase
    end
    // The parser aliases the chroma address to luma for a shared table.
    // An absent table selects literal 4, independent of the previous frame.
    wire use_chroma = input_plane != 0 && matrix_c_addr != matrix_y_addr;
    wire use_default = use_chroma ? matrix_c_addr == 0 : matrix_y_addr == 0;
    wire matrix_write = read_accepted && !parser_owns_read && !mem_rsp_error &&
                        (state == MATRIX_Y || state == MATRIX_C);
    assign plane_running = state == FEED_PLANE || state == WAIT_PLANE;
    assign pixel_valid = !rst && output_valid;
    assign output_advance = !output_valid || pixel_ready;
    assign plane_has_destination = frame_active && meta_used != 0;
    assign {output_slice, output_mbx, output_mby, decoded_plane} = metadata[meta_read];
    assign decoded_x = decoded_plane == 0 ?
                     {output_mbx, 4'd0} + {5'd0, block_number[4:2], block_number[0], col} :
                     {1'b0, output_mbx, 3'd0} + {5'd0, block_number[4:1], col};
    assign decoded_y = {output_mby, 4'd0}
                     + {8'd0, (decoded_plane == 0 ? block_number[1] : block_number[0]), 3'd0};

    // Slice-owned workers always issue Y, Cb and Cr in order. Aborts reset
    // both pointers, and the next frame starts only after all reports drain.
    `ifndef SYNTHESIS
    always @(posedge clk) if (!path_rst && OVERLAP && meta_push) begin
        assert (plane.write_bank == input_plane);
        assert (input_plane == 0 ? log2_blocks <= 5 : log2_blocks <= 4);
    end
    `endif
    p4v2_prores_plane_decode #(.PACK_422(OVERLAP)) plane (
        .clk, .rst(path_rst), .start_valid(plane_start), .start_ready(plane_start_ready),
        .log2_blocks, .quant_index(quant), .matrix_write,
        .matrix_address({state == MATRIX_C, matrix_word}), .matrix_data(mem_rsp_data),
        .use_chroma, .use_default,
        .in_valid(word_valid && plane_running), .in_ready(plane_input_ready), .in_word(word),
        .in_bytes(word_length), .in_last(word_last),
        .pixel_valid(plane_pixel_valid), .pixel_ready(output_advance && plane_has_destination),
        .pixels(decoded_pixels),
        .pixel_block(block_number), .pixel_col(col), .pixel_plane_last(plane_pixel_last),
        .done_valid(plane_done), .done_ready(plane_done_ready), .done_status(plane_status)
    );

    // These fields are selected only after an offered request stalls.
    // Sample them independently of downstream ready while the slot is free.
    always_ff @(posedge clk) begin
        if (!request_held) begin
            held_offset <= candidate_offset;
            held_bytes <= candidate_bytes;
            held_span <= candidate_span;
            held_is_parser <= choose_parser;
        end
    end

    // If the head empties on this edge, bypass a returning payload
    // directly into it. Otherwise a second reply waits behind the head.
    // Simultaneous enqueue and dequeue use distinct RAM addresses.
    wire payload_return = state == FEED_PLANE && read_accepted;
    wire word_take = plane_running && word_valid && plane_input_ready;
    wire advance_head = !word_valid || (word_take && buffered_bytes <= 4'd4);
    wire ahead_take = ahead_valid && advance_head;
    wire ahead_put = payload_return && (ahead_valid || !advance_head);
    always_ff @(posedge clk) begin
        if (advance_head)
            word_buffer <= ahead_valid ? ahead_data : mem_rsp_data;
        else if (word_take)
            word_buffer <= word_buffer >> 32;
        if (ahead_put)
            ahead_queue[ahead_write] <= {read_length, mem_rsp_data};
    end
    always_ff @(posedge clk) begin
        if (rst || state == ABORT) begin
            buffered_bytes <= 0;
            ahead_read <= 0;
            ahead_write <= 0;
            ahead_used <= 0;
        end else begin
            if (advance_head)
                buffered_bytes <= ahead_valid ? ahead_bytes : (payload_return ? read_length : 4'd0);
            else if (word_take)
                buffered_bytes <= buffered_bytes - {1'b0, word_length};
            if (ahead_put) ahead_write <= ahead_write + 1'b1;
            if (ahead_take) ahead_read <= ahead_read + 1'b1;
            case ({ahead_put, ahead_take})
                2'b10: ahead_used <= ahead_used + 1'b1;
                2'b01: ahead_used <= ahead_used - 1'b1;
                default: ;
            endcase
        end
    end
`ifndef SYNTHESIS
    always @(posedge clk) if (!rst && state != ABORT) begin
        assert (buffered_bytes <= 8 && ahead_used <= 16);
        assert (ahead_write - ahead_read == ahead_used[3:0]);
        if (ahead_valid) begin
            assert (OVERLAP && word_valid && plane_running);
            assert (ahead_bytes >= 1 && ahead_bytes <= 8);
        end
        if (ahead_take && ahead_put) assert (ahead_read != ahead_write);
        if (ahead_full) begin
            if (pending_read) assert (choose_parser && parser_owns_read);
            if (mem_req_valid) assert (choose_parser && request_is_parser);
        end
        if (slice_valid && slice_ready && state != WAIT_SLICE)
            assert (cr_tail && !slice_owned);
        if (choose_parser && state != WAIT_SLICE)
            assert (cr_tail && state == WAIT_PLANE && bytes_remaining == 0 && payload_left == 0);
        if (slice_valid && slice_ready)
            assert (slice_owned == (WORKER_INDEX < 0 || int'(next_slice) % WORKERS == WORKER_INDEX));
        if (payload_return)
            assert (!ahead_full && read_length != 0);
        if (last_input_accepted) begin
            assert (state == WAIT_PLANE && !ahead_valid);
            if (pending_read) assert (choose_parser && parser_owns_read);
        end
        if (meta_push || done_valid)
            assert (!word_valid && !ahead_valid && !pending_read);
    end
`endif

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            pending_read <= 1'b0;
            request_held <= 1'b0;
            meta_write <= 0;
            meta_read <= 0;
            meta_used <= 0;
            output_valid <= 1'b0;
        end else begin
            // Once offered, a provisional pixel beat remains valid through a
            // later frame failure until the sink accepts it.
            if (output_advance) begin
                output_valid <= plane_has_destination && plane_pixel_valid;
                if (plane_has_destination && plane_pixel_valid) begin
                    pixel_plane <= decoded_plane;
                    pixel_x <= decoded_x;
                    pixel_y <= decoded_y;
                    pixels <= decoded_pixels;
                    pixel_slice <= output_slice;
                    pixel_slice_last <= decoded_plane == 2 && plane_pixel_last;
                end
            end
            if (mem_req_valid) begin
                if (mem_req_ready) begin
                    request_held <= 1'b0;
                    pending_read <= 1'b1;
                    parser_owns_read <= request_is_parser;
                end else if (!request_held) begin
                    request_held <= 1'b1;
                end
            end
            if (read_accepted) pending_read <= 1'b0;
            if (slice_valid && slice_ready) next_slice <= next_slice + 1'b1;
            if (meta_push) begin
                metadata[meta_write] <= {slice_index, mbx, mby, input_plane};
                meta_write <= meta_write + 1'b1;
            end
            if (meta_pop) meta_read <= meta_read + 1'b1;
            meta_used <= meta_used + {4'd0, meta_push} - {4'd0, meta_pop};
            if (parser_done && parser_done_ready && parser_status == 0)
                picture_complete <= 1'b1;

            if (read_accepted && !parser_owns_read && mem_rsp_error) begin
                done_status <= 5'd31;
                state <= ABORT;
            end else if (parser_done && parser_done_ready && parser_status != 0) begin
                done_status <= {1'b0, parser_status};
                state <= ABORT;
            end else if (plane_done && plane_done_ready && plane_status != 0) begin
                done_status <= {2'b10, plane_status};
                state <= ABORT;
            end else case (state)
                IDLE: if (start_valid && start_ready) begin
                    done_status <= 0;
                    matrix_valid <= 1'b0;
                    picture_complete <= 1'b0;
                    next_slice <= 0;
                    state <= WAIT_SLICE;
                end
                WAIT_SLICE: if (slice_valid) begin
                    if (slice_owned) begin
                        slice_index <= next_slice;
                        mbx <= slice_mbx;
                        mby <= slice_mby;
                        quant <= slice_quant;
                        offset[0] <= slice_y_offset;
                        offset[1] <= slice_cb_offset;
                        offset[2] <= slice_cr_offset;
                        length[0] <= slice_y_bytes;
                        length[1] <= slice_cb_bytes;
                        length[2] <= slice_cr_bytes;
                        log2_blocks <= {1'b0, log2_mbs} + 3'd2;
                        input_plane <= 0;
                        if (!matrix_valid) begin
                            matrix_y_addr <= matrix_y;
                            matrix_c_addr <= matrix_c;
                            matrix_word <= 0;
                            if (matrix_y != 0) state <= MATRIX_Y;
                            else if (matrix_c != 0) state <= MATRIX_C;
                            else begin
                                matrix_valid <= 1'b1;
                                state <= START_PLANE;
                            end
                        end else state <= START_PLANE;
                    end
                end else if (picture_complete && meta_used == 0 && !output_valid) state <= COMPLETE;
                MATRIX_Y: if (read_accepted) begin
                    matrix_word <= matrix_word + 1'b1;
                    if (matrix_word == 3'd7) begin
                        if (matrix_c_addr != 0 && matrix_c_addr != matrix_y_addr)
                            state <= MATRIX_C;
                        else begin
                            matrix_valid <= 1'b1;
                            state <= START_PLANE;
                        end
                    end
                end
                MATRIX_C: if (read_accepted) begin
                    matrix_word <= matrix_word + 1'b1;
                    if (matrix_word == 3'd7) begin
                        matrix_valid <= 1'b1;
                        state <= START_PLANE;
                    end
                end
                START_PLANE: if (meta_push) begin
                    if (input_plane==0)
                        payload_left <= length[0] + length[1] + length[2];
                    read_offset <= offset[input_plane];
                    bytes_remaining <= length[input_plane];
                    state <= FEED_PLANE;
                end
                FEED_PLANE: if (read_accepted) begin
                    payload_left <= payload_left - {12'd0,read_length};
`ifndef SYNTHESIS
                    assert (payload_left >= {12'd0,read_length});
                    if (input_plane==2) assert (payload_left==bytes_remaining);
`endif
                    read_offset <= read_offset + {20'd0, read_length};
                    bytes_remaining <= bytes_remaining - {12'd0, read_length};
                    if (bytes_remaining <= {12'd0, MAX_PAYLOAD_READ}) state <= WAIT_PLANE;
                end
                WAIT_PLANE: if (OVERLAP ? last_input_accepted : plane_done) begin
                    if (input_plane == 2)
                        state <= WAIT_SLICE;
                    else begin
                        if (input_plane == 0) log2_blocks <= log2_blocks - 1'b1;
                        input_plane <= input_plane + 1'b1;
                        state <= START_PLANE;
                    end
                end
                ABORT: begin
                    meta_read <= 0;
                    meta_write <= 0;
                    meta_used <= 0;
                    if (!pending_read && !request_held && !output_valid) state <= COMPLETE;
                end
                COMPLETE: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
