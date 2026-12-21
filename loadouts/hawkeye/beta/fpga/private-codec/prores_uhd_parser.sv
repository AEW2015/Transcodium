// Progressive UHD ProRes 4:2:2 structure parser, SMPTE RDD 36 sections 5-6.
// The host selects the apcn session using the container tag and packet timestamps.
// Input is one complete DMA-resident frame. All offsets are relative to that frame.
// A read requests 1..8 bytes with the lowest address in bits [7:0].
// The adapter discards an outstanding response at synchronous reset.
// Slice outputs are provisional until the terminal successful completion.
module p4v2_prores_uhd_parser #(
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
    input  logic mem_rsp_valid,
    output logic mem_rsp_ready,
    input  logic [63:0] mem_rsp_data,
    input  logic mem_rsp_error,

    output logic slice_valid, slice_owned,
    input  logic slice_ready,
    output logic [7:0] slice_mb_x, slice_mb_y,
    output logic [3:0] slice_macroblocks,
    output logic [7:0] slice_record_quant,
    output logic [23:0] slice_y_offset, slice_cb_offset, slice_cr_offset,
    output logic [15:0] slice_y_bytes, slice_cb_bytes, slice_cr_bytes,
    // Offset zero means all weights equal four. A missing chroma matrix uses luma.
    output logic [7:0] luma_matrix_offset, chroma_matrix_offset,

    output logic done_valid,
    input  logic done_ready,
    output logic [3:0] done_status
);
    localparam logic [23:0] MAX_FRAME_BYTES = 24'h800000;
    localparam logic [7:0] MB_COLS = 8'd240;
    localparam logic [15:0] MB_COUNT = 16'd32400;
    localparam logic [3:0] OK = 0, BAD_DESCRIPTOR = 1, BAD_FRAME = 2,
        UNSUPPORTED = 3, BAD_MATRIX = 4, BAD_PICTURE = 5, BAD_TABLE = 6,
        BAD_SLICE = 7, BAD_STUFFING = 8, MEM_ERROR = 9;

    typedef enum logic [3:0] {
        IDLE, FRAME_0, FRAME_1, FRAME_2, FRAME_3, CHECK_FRAME, MATRIX,
        PICTURE, CHECK_PICTURE, SLICE_SIZE, SLICE_HEADER, CHECK_SLICE,
        EMIT_SLICE, STUFFING, COMPLETE
    } state_t;
    state_t state;

    logic read_pending;
    logic [23:0] packet_bytes, picture_offset, picture_end;
    logic [223:0] frame_header;
    logic [15:0] frame_header_bytes;
    logic [7:0] matrix_progress, matrix_limit;
    logic [63:0] picture_header;
    logic [31:0] picture_length;
    logic [4:0] picture_header_bytes;
    logic [1:0] slice_log2;
    logic [15:0] count_from_geometry, slices_left;
    logic [23:0] table_offset, payload_offset, stuffing_offset;
    logic [23:0] table_start, payload_start;
    logic [15:0] current_slice_bytes;
    // Stage 64 sizes while five neighbouring cache lines are available.
    // Smaller groups of 16 and the final 0..15 singles retain T58's exact
    // fetch shape. First read of each group coincides with its last write
    // to a different address. Never depend on reset or mixed-port data.
    (* ramstyle = "M20K, no_rw_check" *) logic [63:0] size_table[0:15];
    logic [63:0] sizes;
    logic [6:0] sizes_left;
    logic [3:0] fill_word;
    logic [5:0] size_index;
    wire size_cached = sizes_left != 0;
    wire fetch_group = slices_left >= 16'd16;
    wire full_group = slices_left >= 16'd64;
    wire last_fill = fill_word == (full_group ? 4'd15 : 4'd3);
    wire [15:0] size_bytes = size_cached ? sizes[{size_index[1:0],4'b0}+:16] : mem_rsp_data[15:0];
    wire [15:0] decoded_size = {size_bytes[7:0], size_bytes[15:8]};
    logic [47:0] slice_header;
    logic [4:0] current_header_bytes;
    logic [15:0] current_y_bytes, current_cb_bytes;
    logic [17:0] minimum_slice_bytes;
    logic [23:0] remaining_stuffing;
    logic [7:0] next_x;
    logic reading, read_fire, matrix_bad, stuffing_bad;
    localparam int OWNER_BITS = $clog2(WORKERS);
    logic [OWNER_BITS-1:0] slice_worker;
    assign slice_owned = WORKER_INDEX < 0 || slice_worker == OWNER_BITS'(WORKER_INDEX);

    assign frame_header_bytes = {frame_header[8*8 +: 8], frame_header[8*9 +: 8]};
    assign picture_header_bytes = picture_header[7:3];
    assign picture_length = {picture_header[15:8], picture_header[23:16],
                             picture_header[31:24], picture_header[39:32]};
    assign slice_log2 = picture_header[61:60];
    assign count_from_geometry = MB_COUNT >> slice_log2;
    assign table_start = picture_offset + {19'd0, picture_header_bytes};
    assign payload_start = table_start + {7'd0, count_from_geometry, 1'b0};
    assign current_header_bytes = slice_header[7:3];
    assign current_y_bytes = {slice_header[23:16], slice_header[31:24]};
    assign current_cb_bytes = {slice_header[39:32], slice_header[47:40]};
    assign minimum_slice_bytes = {13'd0, current_header_bytes}
                                 + {2'd0, current_y_bytes} + {2'd0, current_cb_bytes};
    assign remaining_stuffing = packet_bytes - stuffing_offset;
    assign next_x = slice_mb_x + {4'd0, slice_macroblocks};

    wire group_write = state==SLICE_SIZE && read_fire && !mem_rsp_error && fetch_group;
    wire load_next = state==SLICE_SIZE && sizes_left>1 && size_index[1:0]==3;
    wire [3:0] read_word = load_next ? size_index[5:2]+4'd1 : 4'd0;
    always_ff @(posedge clk) begin
        if (group_write)
            size_table[fill_word] <= mem_rsp_data;
        if ((group_write && last_fill) || load_next)
            sizes <= size_table[read_word];
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk) if (!rst) begin
        assert (!(load_next && group_write));
        if (group_write && last_fill) assert (read_word != fill_word);
        if (load_next) assert (size_index[5:2] != 15);
    end
`endif

    assign start_ready = !rst && state == IDLE;
    assign slice_valid = !rst && state == EMIT_SLICE;
    assign done_valid = !rst && state == COMPLETE;
    assign mem_req_valid = !rst && reading && !read_pending;
    assign mem_rsp_ready = !rst && read_pending;
    assign read_fire = mem_rsp_valid && mem_rsp_ready;

    always_comb begin
        reading = 1'b1;
        mem_req_bytes = 4'd8;
        case (state)
            FRAME_0: mem_req_offset = 24'd0;
            FRAME_1: mem_req_offset = 24'd8;
            FRAME_2: mem_req_offset = 24'd16;
            FRAME_3: begin
                mem_req_offset = 24'd24;
                mem_req_bytes = 4'd4;
            end
            MATRIX: mem_req_offset = {16'd0, matrix_progress};
            PICTURE: mem_req_offset = picture_offset;
            SLICE_SIZE: begin
                reading = !size_cached;
                mem_req_offset = table_offset;
                mem_req_bytes = fetch_group ? 4'd8 : 4'd2;
            end
            SLICE_HEADER: begin
                mem_req_offset = payload_offset;
                mem_req_bytes = 4'd6;
            end
            STUFFING: begin
                mem_req_offset = stuffing_offset;
                if (remaining_stuffing < 24'd8)
                    mem_req_bytes = remaining_stuffing[3:0];
            end
            default: begin
                reading = 1'b0;
                mem_req_offset = 24'd0;
            end
        endcase
    end

    always_comb begin
        matrix_bad = 1'b0;
        stuffing_bad = 1'b0;
        for (int lane = 0; lane < 8; lane++) begin
            if (mem_rsp_data[8*lane +: 8] < 8'd2 || mem_rsp_data[8*lane +: 8] > 8'd63)
                matrix_bad = 1'b1;
            if (4'(lane) < mem_req_bytes && mem_rsp_data[8*lane +: 8] != 8'd0)
                stuffing_bad = 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            read_pending <= 1'b0;
        end else begin
            if (mem_req_valid && mem_req_ready)
                read_pending <= 1'b1;
            if (read_fire)
                read_pending <= 1'b0;

            if (read_fire && mem_rsp_error) begin
                done_status <= MEM_ERROR;
                state <= COMPLETE;
            end else case (state)
                IDLE: if (start_valid) begin
                    packet_bytes <= frame_bytes;
                    sizes_left <= 0;
                    size_index <= 0;
                    fill_word <= 0;
                    done_status <= OK;
                    if (frame_bytes < 24'd36 || frame_bytes > MAX_FRAME_BYTES) begin
                        done_status <= BAD_DESCRIPTOR;
                        state <= COMPLETE;
                    end else state <= FRAME_0;
                end
                FRAME_0: if (read_fire) begin
                    frame_header[63:0] <= mem_rsp_data;
                    state <= FRAME_1;
                end
                FRAME_1: if (read_fire) begin
                    frame_header[127:64] <= mem_rsp_data;
                    state <= FRAME_2;
                end
                FRAME_2: if (read_fire) begin
                    frame_header[191:128] <= mem_rsp_data;
                    state <= FRAME_3;
                end
                FRAME_3: if (read_fire) begin
                    frame_header[223:192] <= mem_rsp_data[31:0];
                    state <= CHECK_FRAME;
                end
                CHECK_FRAME: begin
                    picture_offset <= {8'd0, frame_header_bytes} + 24'd8;
                    matrix_progress <= 8'd28;
                    matrix_limit <= 8'd28 + (frame_header[217] ? 8'd64 : 8'd0)
                                          + (frame_header[216] ? 8'd64 : 8'd0);
                    luma_matrix_offset <= frame_header[217] ? 8'd28 : 8'd0;
                    chroma_matrix_offset <= frame_header[216] && frame_header[217] ? 8'd92
                                          : (frame_header[216] || frame_header[217] ? 8'd28 : 8'd0);
                    if ({frame_header[7:0], frame_header[15:8], frame_header[23:16],
                         frame_header[31:24]} != {8'd0, packet_bytes} ||
                        frame_header[63:32] != 32'h66706369 ||
                        frame_header_bytes < 16'd20 ||
                        {8'd0, frame_header_bytes} + 24'd16 > packet_bytes) begin
                        done_status <= BAD_FRAME;
                        state <= COMPLETE;
                    end else if (frame_header[95:88] > 8'd1 ||
                                 frame_header[159:128] != 32'h7008000f ||
                                 frame_header[167:166] != 2'd2 || frame_header[163:162] != 0 ||
                                 frame_header[203:200] != 0 ||
                                 (frame_header[171:168] != 0 && frame_header[171:168] != 4'd5) ||
                                 frame_header[199:176] != 24'h010101) begin
                        done_status <= UNSUPPORTED;
                        state <= COMPLETE;
                    end else if (frame_header_bytes < 16'd20
                                 + (frame_header[217] ? 16'd64 : 16'd0)
                                 + (frame_header[216] ? 16'd64 : 16'd0)) begin
                        done_status <= BAD_MATRIX;
                        state <= COMPLETE;
                    end else state <= (frame_header[217:216] != 0) ? MATRIX : PICTURE;
                end
                MATRIX: if (read_fire) begin
                    matrix_progress <= matrix_progress + 8'd8;
                    if (matrix_bad) begin
                        done_status <= BAD_MATRIX;
                        state <= COMPLETE;
                    end else if (matrix_progress + 8'd8 == matrix_limit)
                        state <= PICTURE;
                end
                PICTURE: if (read_fire) begin
                    picture_header <= mem_rsp_data;
                    state <= CHECK_PICTURE;
                end
                CHECK_PICTURE: begin
                    picture_end <= picture_offset + picture_length[23:0];
                    table_offset <= table_start;
                    payload_offset <= payload_start;
                    slices_left <= count_from_geometry;
                    slice_worker <= 0;
                    slice_mb_x <= 0;
                    slice_mb_y <= 0;
                    slice_macroblocks <= 4'd1 << slice_log2;
                    if (picture_header_bytes < 5'd8 ||
                        picture_length > {8'd0, packet_bytes - picture_offset} ||
                        picture_length < {27'd0, picture_header_bytes} + {15'd0, count_from_geometry, 1'b0}) begin
                        done_status <= BAD_PICTURE;
                        state <= COMPLETE;
                    end else state <= SLICE_SIZE;
                end
                SLICE_SIZE: if (read_fire && fetch_group) begin
                    // Complete the group before publishing its first size.
                    table_offset <= table_offset + 24'd8;
                    fill_word <= last_fill ? 4'd0 : fill_word + 1'b1;
                    if (last_fill) begin
                        size_index <= 0;
                        sizes_left <= full_group ? 7'd64 : 7'd16;
                    end
                end else if (size_cached || read_fire) begin
                    if (size_cached) begin
                        size_index <= size_index + 1'b1;
                        sizes_left <= sizes_left - 1'b1;
                    end else table_offset <= table_offset + 24'd2;
                    current_slice_bytes <= decoded_size;
                    if (decoded_size < 16'd9 ||
                        {8'd0, decoded_size} > picture_end - payload_offset) begin
                        done_status <= BAD_TABLE;
                        state <= COMPLETE;
                    // All workers walk the bounded size table. Only the
                    // owner fetches and validates this slice's header.
                    end else if (!slice_owned)
                        state <= EMIT_SLICE;
                    else state <= SLICE_HEADER;
                end
                SLICE_HEADER: if (read_fire) begin
                    slice_header <= mem_rsp_data[47:0];
                    state <= CHECK_SLICE;
                end
                CHECK_SLICE: begin
                    slice_record_quant <= slice_header[15:8];
                    slice_y_bytes <= current_y_bytes;
                    slice_cb_bytes <= current_cb_bytes;
                    slice_cr_bytes <= current_slice_bytes - minimum_slice_bytes[15:0];
                    slice_y_offset <= payload_offset + {19'd0, current_header_bytes};
                    slice_cb_offset <= payload_offset + {19'd0, current_header_bytes} + {8'd0, current_y_bytes};
                    slice_cr_offset <= payload_offset + {6'd0, minimum_slice_bytes};
                    if (current_header_bytes < 5'd6 || current_y_bytes == 0 || current_cb_bytes == 0 ||
                        minimum_slice_bytes >= {2'd0, current_slice_bytes} ||
                        slice_header[15:8] < 8'd1 || slice_header[15:8] > 8'd224) begin
                        done_status <= BAD_SLICE;
                        state <= COMPLETE;
                    end else state <= EMIT_SLICE;
                end
                EMIT_SLICE: if (slice_ready) begin
                    slice_worker <= slice_worker == OWNER_BITS'(WORKERS-1) ? '0 : slice_worker + 1'b1;
                    if (next_x == MB_COLS) begin
                        slice_mb_x <= 0;
                        slice_mb_y <= slice_mb_y + 1'b1;
                    end else slice_mb_x <= next_x;
                    payload_offset <= payload_offset + {8'd0, current_slice_bytes};
                    slices_left <= slices_left - 1'b1;
                    if (slices_left != 16'd1)
                        state <= SLICE_SIZE;
                    else if (payload_offset + {8'd0, current_slice_bytes} != picture_end) begin
                        done_status <= BAD_TABLE;
                        state <= COMPLETE;
                    end else if (picture_end == packet_bytes)
                        state <= COMPLETE;
                    else begin
                        stuffing_offset <= picture_end;
                        state <= STUFFING;
                    end
                end
                STUFFING: if (read_fire) begin
                    stuffing_offset <= stuffing_offset + {20'd0, mem_req_bytes};
                    if (stuffing_bad) begin
                        done_status <= BAD_STUFFING;
                        state <= COMPLETE;
                    end else if (remaining_stuffing <= 24'd8)
                        state <= COMPLETE;
                end
                COMPLETE: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
