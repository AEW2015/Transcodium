`timescale 1ns/1ps

// One demuxed icpf packet per input transaction. Slice payload bytes are
// provisional until the packet status is accepted.
module prores422_packet_parser #(
    parameter int unsigned MAX_WIDTH = 4096,
    parameter int unsigned MAX_HEIGHT = 2160,
    parameter int unsigned MAX_PACKET_BYTES = 8*1024*1024,
    parameter int unsigned MAX_SLICES = 8192,
    parameter bit WIDE_INPUT = 0,
    parameter bit ALLOW_ALIGNMENT_PADDING = 0
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [7:0] in_data,
    output logic in_ready,
    input  logic in_pair, in_second_last,
    input  logic [7:0] in_second,
    output logic pair_ready,

    output logic frame_valid,
    input  logic frame_ready,
    output logic [15:0] width, height, slice_count,
    output logic [7:0] color_primaries, transfer_characteristics, matrix_coefficients,
    input  logic [5:0] qmat_index,
    output logic [7:0] luma_qmat, chroma_qmat,

    output logic slice_valid,
    input  logic slice_ready,
    output logic [15:0] slice_index,
    output logic [12:0] slice_mb_x, slice_mb_y,
    output logic [3:0] slice_mb_width,
    output logic [9:0] slice_qscale,
    output logic [15:0] slice_y_bytes, slice_u_bytes, slice_v_bytes,

    output logic payload_valid, payload_last,
    input  logic payload_ready,
    output logic [1:0] payload_plane,
    output logic [7:0] payload_data,
    output logic payload_pair,
    output logic [7:0] payload_second,

    output logic status_valid,
    input  logic status_ready,
    output logic [2:0] packet_status
);
    localparam int TABLE_ADDR_BITS = $clog2(MAX_SLICES);
    localparam logic [2:0] PASS = 0, BAD_ATOM = 1, BAD_FRAME = 2,
        BAD_PICTURE = 3, BAD_TABLE = 4, BAD_SLICE = 5, BAD_LENGTH = 6;

    typedef enum logic [4:0] {
        ATOM, ATOM_CHECK, FRAME, FRAME_CHECK, FRAME_MATRICES,
        PICTURE, PICTURE_GEOMETRY, PICTURE_COUNT, PICTURE_CHECK, TABLE, TABLE_CHECK, FRAME_INFO,
        SLICE_LOOKUP, SLICE_HEADER, SLICE_CHECK, SLICE_INFO, PAYLOAD,
        PADDING, DISCARD, STATUS
    } state_t;

    state_t state;
    logic [31:0] offset, frame_bytes, signature, picture_bytes, table_bytes;
    logic [15:0] frame_header_bytes, table_index;
    logic [7:0] field_index, frame_version, frame_flags, alpha_flags, qscale_raw;
    logic [7:0] luma_matrix [0:63], chroma_matrix [0:63];
    logic [1:0] matrix_flags;
    logic [1:0] slice_width_log;
    logic [4:0] picture_header_bytes, slice_header_bytes;
    logic [7:0] size_msb;
    (* ram_style = "block" *) logic [15:0] slice_sizes [0:MAX_SLICES-1];
    logic [15:0] slice_bytes, remaining, explicit_v_bytes;
    logic end_seen;
    wire [12:0] mb_width  = 13'(({1'b0, width}  + 17'd15) >> 4);
    wire [12:0] mb_height = 13'(({1'b0, height} + 17'd15) >> 4);
    wire [3:0] default_mb = 4'd1 << slice_width_log;
    wire [3:0] tail_mb = 4'(mb_width) & (default_mb - 4'd1);
    wire [12:0] slices_per_row = (mb_width >> slice_width_log) +
        13'(tail_mb[0]) + 13'(tail_mb[1]) + 13'(tail_mb[2]);
    logic [12:0] picture_slices_per_row;
    logic [25:0] geometric_slice_count;
    wire [7:0] matrix_bytes = (matrix_flags[1] ? 8'd64 : 8'd0) +
                              (matrix_flags[0] ? 8'd64 : 8'd0);
    wire [17:0] y_u_end = 18'(slice_y_bytes) +
                           18'(slice_u_bytes) + 18'(slice_header_bytes);
    wire [17:0] all_planes_end = y_u_end + 18'(explicit_v_bytes);
    wire [15:0] table_entry = {size_msb, in_data};
    wire [12:0] mb_left = mb_width - slice_mb_x;
    wire [31:0] picture_capacity = frame_bytes - 32'(frame_header_bytes) - 8;
    wire has_padding = picture_bytes != picture_capacity;
    wire allowed_padding = ALLOW_ALIGNMENT_PADDING && picture_bytes < picture_capacity &&
                           picture_capacity - picture_bytes <= 3;

    assign frame_valid = state == FRAME_INFO;
    assign slice_valid = state == SLICE_INFO;
    assign payload_valid = state == PAYLOAD && in_valid;
    // Each handshake stops at the current plane boundary. The upstream
    // reservoir retains a second byte that belongs to the following plane.
    wire take_pair = WIDE_INPUT && state == PAYLOAD && in_pair && !in_last && remaining > 1;
    wire [1:0] accepted_bytes = take_pair ? 2'd2 : 2'd1;
    wire accepted_last = take_pair ? in_second_last : in_last;
    assign pair_ready = take_pair && in_ready;
    assign payload_last = remaining == 16'(accepted_bytes);
    assign payload_pair = take_pair;
    assign payload_second = in_second;
    assign payload_data = in_data;
    assign status_valid = state == STATUS;
    assign in_ready = state == ATOM || state == FRAME || state == FRAME_MATRICES ||
                      state == PICTURE || state == TABLE || state == SLICE_HEADER ||
                      (state == PAYLOAD && payload_ready) || state == PADDING || state == DISCARD;
    wire byte_accept = in_valid && in_ready;

    function automatic logic [3:0] fit_slice(
        input logic [12:0] left, input logic [3:0] preferred
    );
        if (left >= 13'(preferred))
            return preferred;
        if (left >= 4)
            return 4;
        if (left >= 2)
            return 2;
        return 1;
    endfunction

    task automatic reject(input logic [2:0] code);
        packet_status <= code;
        state <= end_seen || (byte_accept && accepted_last) ? STATUS : DISCARD;
    endtask

    // The lookup state provides one cycle for the synchronous size table.
    always_ff @(posedge clk) begin
        if (state == TABLE && byte_accept && field_index[0])
            slice_sizes[table_index[TABLE_ADDR_BITS-1:0]] <= table_entry;
        if (state == SLICE_LOOKUP)
            slice_bytes <= slice_sizes[slice_index[TABLE_ADDR_BITS-1:0]];
        if (state == FRAME_MATRICES && byte_accept) begin
            if (matrix_flags[1] && !field_index[6])
                luma_matrix[field_index[5:0]] <= in_data;
            else
                chroma_matrix[field_index[5:0]] <= in_data;
        end
        luma_qmat <= matrix_flags[1] ? luma_matrix[qmat_index] : 8'd4;
        if (matrix_flags[0])
            chroma_qmat <= chroma_matrix[qmat_index];
        else
            chroma_qmat <= matrix_flags[1] ? luma_matrix[qmat_index] : 8'd4;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= ATOM;
            offset <= 0;
            field_index <= 0;
            end_seen <= 0;
        end else begin
            if (byte_accept && state != DISCARD) begin
                offset <= offset + 32'(accepted_bytes);
                field_index <= field_index + 8'(accepted_bytes);
                end_seen <= accepted_last;
            end

            if (byte_accept && state != ATOM && state != DISCARD &&
                (offset + 32'(accepted_bytes) > frame_bytes ||
                 accepted_last != (offset + 32'(accepted_bytes) == frame_bytes))) begin
                reject(BAD_LENGTH);
            end else begin
                case (state)
                    ATOM: if (byte_accept) begin
                        if (field_index < 4)
                            frame_bytes <= {frame_bytes[23:0], in_data};
                        else
                            signature <= {signature[23:0], in_data};
                        if (field_index == 7)
                            state <= ATOM_CHECK;
                        else if (in_last)
                            reject(BAD_LENGTH);
                    end
                    ATOM_CHECK: begin
                        if (signature != 32'h69637066 ||
                            frame_bytes < 36 || frame_bytes > MAX_PACKET_BYTES)
                            reject(BAD_ATOM);
                        else if (end_seen)
                            reject(BAD_LENGTH);
                        else begin
                            field_index <= 0;
                            state <= FRAME;
                        end
                    end
                    FRAME: if (byte_accept) begin
                        case (field_index)
                            0, 1: frame_header_bytes <= {frame_header_bytes[7:0], in_data};
                            3: frame_version <= in_data;
                            8, 9: width <= {width[7:0], in_data};
                            10, 11: height <= {height[7:0], in_data};
                            12: frame_flags <= in_data;
                            14: color_primaries <= in_data;
                            15: transfer_characteristics <= in_data;
                            16: matrix_coefficients <= in_data;
                            17: alpha_flags <= in_data;
                            19: begin
                                matrix_flags <= in_data[1:0];
                                state <= FRAME_CHECK;
                            end
                            default: ;
                        endcase
                    end
                    FRAME_CHECK: begin
                        if (frame_version > 1 || frame_flags[7:6] != 2'b10 ||
                            frame_flags[3:2] != 0 || alpha_flags[3:0] != 0 ||
                            width == 0 || 32'(width) > MAX_WIDTH ||
                            height == 0 || 32'(height) > MAX_HEIGHT ||
                            frame_header_bytes != 16'd20 + 16'(matrix_bytes) ||
                            frame_bytes < 32'(frame_header_bytes) + 16)
                            reject(BAD_FRAME);
                        else begin
                            field_index <= 0;
                            state <= matrix_flags != 0 ? FRAME_MATRICES : PICTURE;
                        end
                    end
                    FRAME_MATRICES: if (byte_accept &&
                                              field_index + 8'd1 == matrix_bytes) begin
                        field_index <= 0;
                        state <= PICTURE;
                    end
                    PICTURE: if (byte_accept) begin
                        case (field_index)
                            0: picture_header_bytes <= in_data[7:3];
                            1, 2, 3, 4: picture_bytes <= {picture_bytes[23:0], in_data};
                            7: begin
                                slice_width_log <= in_data[5:4];
                                state <= PICTURE_GEOMETRY;
                            end
                            default: ;
                        endcase
                    end
                    // Only accepted picture-header bytes feed the count. Keep the
                    // stream paused while the full-width geometry is registered.
                    PICTURE_GEOMETRY: begin
                        picture_slices_per_row <= slices_per_row;
                        state <= PICTURE_COUNT;
                    end
                    PICTURE_COUNT: begin
                        geometric_slice_count <= mb_height * picture_slices_per_row;
                        state <= PICTURE_CHECK;
                    end
                    PICTURE_CHECK: begin
                        if (picture_header_bytes != 8 || geometric_slice_count == 0 ||
                            32'(geometric_slice_count) > MAX_SLICES ||
                            (has_padding && !allowed_padding) ||
                            picture_bytes < 8 + (32'(geometric_slice_count) << 1))
                            reject(BAD_PICTURE);
                        else begin
                            slice_count <= 16'(geometric_slice_count);
                            field_index <= 0;
                            table_index <= 0;
                            table_bytes <= 0;
                            state <= TABLE;
                        end
                    end
                    TABLE: if (byte_accept) begin
                        if (!field_index[0])
                            size_msb <= in_data;
                        else if (table_entry < 9 ||
                                 table_bytes + 32'(table_entry) > picture_bytes)
                            reject(BAD_TABLE);
                        else begin
                            table_bytes <= table_bytes + 32'(table_entry);
                            if (table_index + 16'd1 == slice_count)
                                state <= TABLE_CHECK;
                            else
                                table_index <= table_index + 1;
                        end
                    end
                    TABLE_CHECK: begin
                        if (table_bytes + (32'(slice_count) << 1) + 8 != picture_bytes)
                            reject(BAD_TABLE);
                        else
                            state <= FRAME_INFO;
                    end
                    FRAME_INFO: if (frame_ready) begin
                        slice_index <= 0;
                        slice_mb_x <= 0;
                        slice_mb_y <= 0;
                        state <= SLICE_LOOKUP;
                    end
                    SLICE_LOOKUP: begin
                        field_index <= 0;
                        slice_mb_width <= fit_slice(mb_left, default_mb);
                        state <= SLICE_HEADER;
                    end
                    SLICE_HEADER: if (byte_accept) begin
                        case (field_index)
                            0: begin
                                slice_header_bytes <= in_data[7:3];
                                if (in_data[7:3] != 6 && in_data[7:3] != 8)
                                    reject(BAD_SLICE);
                            end
                            1: qscale_raw <= in_data;
                            2, 3: slice_y_bytes <= {slice_y_bytes[7:0], in_data};
                            4, 5: begin
                                slice_u_bytes <= {slice_u_bytes[7:0], in_data};
                                if (field_index == 5 && slice_header_bytes == 6)
                                    state <= SLICE_CHECK;
                            end
                            6, 7: begin
                                explicit_v_bytes <= {explicit_v_bytes[7:0], in_data};
                                if (field_index == 7)
                                    state <= SLICE_CHECK;
                            end
                            default: ;
                        endcase
                    end
                    SLICE_CHECK: begin
                        if (qscale_raw == 0 || qscale_raw > 224 ||
                            slice_y_bytes == 0 || slice_u_bytes == 0 ||
                            y_u_end >= 18'(slice_bytes) ||
                            (slice_header_bytes == 8 &&
                             (explicit_v_bytes == 0 || all_planes_end != 18'(slice_bytes))))
                            reject(BAD_SLICE);
                        else begin
                            slice_v_bytes <= slice_header_bytes == 8 ? explicit_v_bytes :
                                             slice_bytes - 16'(y_u_end);
                            slice_qscale <= qscale_raw > 128 ?
                                (10'(qscale_raw) - 10'd96) << 2 : 10'(qscale_raw);
                            state <= SLICE_INFO;
                        end
                    end
                    SLICE_INFO: if (slice_ready) begin
                        payload_plane <= 0;
                        remaining <= slice_y_bytes;
                        state <= PAYLOAD;
                    end
                    PAYLOAD: if (byte_accept) begin
                        if (!payload_last)
                            remaining <= remaining - 16'(accepted_bytes);
                        else if (payload_plane == 0) begin
                            payload_plane <= 1;
                            remaining <= slice_u_bytes;
                        end else if (payload_plane == 1) begin
                            payload_plane <= 2;
                            remaining <= slice_v_bytes;
                        end else if (slice_index + 16'd1 == slice_count) begin
                            packet_status <= PASS;
                            state <= has_padding ? PADDING : STATUS;
                        end else begin
                            if (slice_mb_x + 13'(slice_mb_width) == mb_width) begin
                                slice_mb_x <= 0;
                                slice_mb_y <= slice_mb_y + 1;
                            end else
                                slice_mb_x <= slice_mb_x + 13'(slice_mb_width);
                            slice_index <= slice_index + 1;
                            state <= SLICE_LOOKUP;
                        end
                    end
                    PADDING: if (byte_accept) begin
                        if (in_data != 0)
                            reject(BAD_LENGTH);
                        else if (accepted_last)
                            state <= STATUS;
                    end
                    DISCARD: if (byte_accept && in_last)
                        state <= STATUS;
                    STATUS: if (status_ready) begin
                        state <= ATOM;
                        offset <= 0;
                        field_index <= 0;
                        end_seen <= 0;
                    end
                    default: state <= ATOM;
                endcase
            end
        end
    end
endmodule
