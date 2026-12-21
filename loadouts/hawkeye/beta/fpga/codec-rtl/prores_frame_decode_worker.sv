// One complete progressive UHD icpf packet in a read-only memory aperture.
// Read replies place the lowest-addressed byte in bits [7:0]. One transaction is
// outstanding. The consumer keeps all pixels provisional until done_status=0.
// The serial mode preserves the first full-frame comparison. The overlapping
// mode issues the next component on bounded decoder credit after the last
// compressed word, and reads up to eight bytes per payload transaction.
module prores_frame_decode_worker #(
    parameter bit OVERLAP = 1'b0,
    parameter int WORKER_INDEX = -1
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [23:0] frame_bytes,
    output logic mem_req_valid,
    input  logic mem_req_ready,
    output logic [23:0] mem_req_offset,
    output logic [3:0] mem_req_bytes,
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
    logic [3:0] held_bytes, candidate_bytes;
    logic parser_start_ready, parser_req_valid, parser_req_ready, parser_rsp_ready;
    logic [23:0] parser_req_offset;
    logic [3:0] parser_req_bytes, parser_status;
    logic parser_done, parser_done_ready, picture_complete;
    logic slice_valid, slice_ready;
    logic [7:0] slice_mbx, slice_mby, slice_quant, matrix_y, matrix_c;
    logic [3:0] slice_mbs;
    logic [23:0] slice_y_offset, slice_cb_offset, slice_cr_offset;
    logic [15:0] slice_y_bytes, slice_cb_bytes, slice_cr_bytes;

    logic matrix_valid;
    logic [7:0] matrix_y_addr, matrix_c_addr;
    logic [511:0] weights_y, weights_c, weights;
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
    assign slice_ready = !rst && state == WAIT_SLICE;
    assign done_valid = !rst && state == COMPLETE;
    assign frame_active = !rst && state != IDLE && state != ABORT && state != COMPLETE;
    assign parser_done_ready = frame_active;
    assign plane_done_ready = (OVERLAP ? frame_active : plane_running) && meta_used != 0;
    assign plane_start = state == START_PLANE && meta_used != 5'd16;
    assign meta_push = plane_start && plane_start_ready;
    assign meta_pop = plane_done && plane_done_ready;

    assign choose_parser = state == WAIT_SLICE;
    assign candidate_valid = choose_parser ? parser_req_valid :
                             (state == MATRIX_Y || state == MATRIX_C ||
                              (state == FEED_PLANE && !word_valid));
    assign mem_req_valid = !rst && !pending_read && (request_held || candidate_valid);
    assign request_is_parser = request_held ? held_is_parser : choose_parser;
    assign mem_req_offset = request_held ? held_offset : candidate_offset;
    assign mem_req_bytes = request_held ? held_bytes : candidate_bytes;
    assign parser_req_ready = request_is_parser && mem_req_valid && mem_req_ready;
    assign mem_rsp_ready = !rst && pending_read && (parser_owns_read ? parser_rsp_ready : 1'b1);
    assign read_accepted = mem_rsp_valid && mem_rsp_ready;
    assign read_length = bytes_remaining < {12'd0, MAX_PAYLOAD_READ} ?
                         bytes_remaining[3:0] : MAX_PAYLOAD_READ;
    assign word_valid = buffered_bytes != 0;
    assign word_length = buffered_bytes < 4'd4 ? buffered_bytes[2:0] : 3'd4;
    assign word = {word_buffer[7:0], word_buffer[15:8], word_buffer[23:16], word_buffer[31:24]};
    assign word_last = bytes_remaining == 0 && buffered_bytes <= 4'd4;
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

    prores_uhd_parser #(.WORKER_INDEX(WORKER_INDEX)) parser (
        .clk, .rst(path_rst), .start_valid(start_valid && start_ready), .start_ready(parser_start_ready),
        .frame_bytes, .mem_req_valid(parser_req_valid), .mem_req_ready(parser_req_ready),
        .mem_req_offset(parser_req_offset), .mem_req_bytes(parser_req_bytes),
        .mem_rsp_valid(pending_read && parser_owns_read && mem_rsp_valid),
        .mem_rsp_ready(parser_rsp_ready), .mem_rsp_data, .mem_rsp_error,
        .slice_valid, .slice_ready, .slice_mb_x(slice_mbx), .slice_mb_y(slice_mby),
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
    assign weights = input_plane == 0 || matrix_c_addr == matrix_y_addr ? weights_y : weights_c;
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

    prores_plane_decode plane (
        .clk, .rst(path_rst), .start_valid(plane_start), .start_ready(plane_start_ready),
        .log2_blocks, .quant_index(quant), .matrix(weights),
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
            held_is_parser <= choose_parser;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            pending_read <= 1'b0;
            request_held <= 1'b0;
            buffered_bytes <= 0;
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
            if (plane_running && word_valid && plane_input_ready) begin
                word_buffer <= word_buffer >> 32;
                buffered_bytes <= buffered_bytes - {1'b0, word_length};
            end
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
                    weights_y <= {64{8'd4}};
                    weights_c <= {64{8'd4}};
                    next_slice <= 0;
                    state <= WAIT_SLICE;
                end
                WAIT_SLICE: if (slice_valid) begin
                    next_slice <= next_slice + 1'b1;
                    if (WORKER_INDEX < 0 || next_slice[1:0] == 2'(WORKER_INDEX)) begin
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
                    weights_y[64*matrix_word +: 64] <= mem_rsp_data;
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
                    weights_c[64*matrix_word +: 64] <= mem_rsp_data;
                    matrix_word <= matrix_word + 1'b1;
                    if (matrix_word == 3'd7) begin
                        matrix_valid <= 1'b1;
                        state <= START_PLANE;
                    end
                end
                START_PLANE: if (meta_push) begin
                    read_offset <= offset[input_plane];
                    bytes_remaining <= length[input_plane];
                    state <= FEED_PLANE;
                end
                FEED_PLANE: if (read_accepted) begin
                    word_buffer <= mem_rsp_data;
                    buffered_bytes <= read_length;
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
                    buffered_bytes <= 0;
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
