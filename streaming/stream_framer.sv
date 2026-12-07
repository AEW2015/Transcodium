// Byte-stream framing primitives. The caller supplies one bounded payload at a time.
module stream_framer #(
    parameter int FIXED_MODE = -1
) (
    input  logic        clk, rst,
    input  logic        request_valid,
    output logic        request_ready,
    input  logic [3:0]  mode,
    input  logic [15:0] size,
    input  logic [15:0] sequence_number,
    input  logic [31:0] timestamp,
    input  logic [31:0] stream_id,
    input  logic [31:0] extra,
    input  logic [15:0] row,
    input  logic [15:0] offset,
    input  logic [6:0]  payload_type,
    input  logic        marker,
    input  logic        frame_id,
    output logic        rejected,
    input  logic        input_valid,
    output logic        input_ready,
    input  logic [7:0]  input_data,
    output logic        output_valid,
    input  logic        output_ready,
    output logic [7:0]  output_data,
    output logic        output_first,
    output logic        output_last
);
    localparam logic [3:0] RTP=0, RTSP=1, GVSP=2, UVC=3, ST20=4, ST22=5,
                           NDI=6, SRT=7, RTMP=8, TS=9, WEBRTC=10, HLS=11, DASH=12;
    logic [3:0] selected;
    logic [3:0] request_mode;
    logic active, first_byte;
    logic [15:0] remaining, payload_size, seq_number, line_number, line_offset, stride_position;
    logic [31:0] stamp, id, metadata;
    logic [6:0] pt;
    logic end_marker, fid;
    logic [7:0] header_size, index, new_header_size, header_byte, rtp_index;
    logic [15:0] interleaved_size;
    logic [31:0] box_size;
    logic valid_request, in_header, padding, final_visible_byte;

    assign request_mode = FIXED_MODE < 0 ? mode : 4'(FIXED_MODE);

    always_comb begin
        valid_request = size != 0;
        new_header_size = 0;
        case (request_mode)
            RTP, WEBRTC: new_header_size = 12;
            RTSP: begin
                new_header_size = 16;
                valid_request = valid_request && size <= 16'd65523;
            end
            GVSP: new_header_size = 8;
            UVC: new_header_size = 2;
            ST20: begin
                new_header_size = 20;
                // 10-bit YCbCr 4:2:2, a single line segment, five bytes per two pixels.
                valid_request = valid_request && size % 16'd5 == 0
                                && !offset[0] && !offset[15] && !row[15];
            end
            ST22: new_header_size = 16;
            NDI: begin
                // One packed UYVY frame. Size is the row count. Row is visible
                // bytes per row, and offset is the source stride in bytes.
                valid_request = valid_request && row != 0 && row[1:0] == 0
                                && offset >= row;
            end
            SRT, TS, HLS: begin
                new_header_size = 8'd188 - size[7:0];
                valid_request = valid_request && size <= 16'd184;
            end
            RTMP: begin
                new_header_size = 12;
                valid_request = valid_request && size <= 16'd128 && timestamp < 32'hffffff;
            end
            DASH: new_header_size = 8;
            default: valid_request = 0;
        endcase
    end

    assign request_ready = !active && !rst;
    assign in_header = index < header_size;
    assign padding = selected == NDI && stride_position >= line_number;
    assign input_ready = active && !in_header && (padding || output_ready) && !rst;
    assign output_valid = active && (in_header || (input_valid && !padding)) && !rst;
    assign output_data = in_header ? header_byte : input_data;
    assign output_first = output_valid && first_byte;
    assign final_visible_byte = selected == NDI ?
        (remaining == 1 && stride_position + 16'd1 == line_number)
        : remaining == 1;
    assign output_last = output_valid && !in_header && final_visible_byte;

    always_comb begin
        interleaved_size = payload_size + 16'd12;
        box_size = {16'd0, payload_size} + 32'd8;
        rtp_index = selected == RTSP ? index - 8'd4 : index;
        header_byte = 0;
        case (selected)
            RTP, RTSP, ST20, ST22, WEBRTC: begin
                case (rtp_index)
                    0: header_byte = 8'h80;
                    1: header_byte = {end_marker, pt};
                    2: header_byte = seq_number[15:8];
                    3: header_byte = seq_number[7:0];
                    4: header_byte = stamp[31:24];
                    5: header_byte = stamp[23:16];
                    6: header_byte = stamp[15:8];
                    7: header_byte = stamp[7:0];
                    8: header_byte = id[31:24];
                    9: header_byte = id[23:16];
                    10: header_byte = id[15:8];
                    11: header_byte = id[7:0];
                    12: header_byte = selected == ST20 ? metadata[15:8] : metadata[31:24];
                    13: header_byte = selected == ST20 ? metadata[7:0] : metadata[23:16];
                    14: header_byte = selected == ST20 ? payload_size[15:8] : metadata[15:8];
                    15: header_byte = selected == ST20 ? payload_size[7:0] : metadata[7:0];
                    16: header_byte = line_number[15:8];
                    17: header_byte = line_number[7:0];
                    18: header_byte = line_offset[15:8];
                    19: header_byte = line_offset[7:0];
                    default: ;
                endcase
                if (selected == RTSP && index < 4) begin
                    case (index)
                        0: header_byte = 8'h24;
                        1: header_byte = metadata[7:0];
                        2: header_byte = interleaved_size[15:8];
                        3: header_byte = interleaved_size[7:0];
                        default: ;
                    endcase
                end
            end
            GVSP: begin
                case (index)
                    2: header_byte = seq_number[15:8]; // Block ID.
                    3: header_byte = seq_number[7:0];
                    4: header_byte = 8'h03; // Data packet, legacy packet ID.
                    5: header_byte = metadata[23:16];
                    6: header_byte = metadata[15:8];
                    7: header_byte = metadata[7:0];
                    default: ;
                endcase
            end
            UVC: header_byte = index == 0 ? 8'd2 : {1'b1, 5'd0, end_marker, fid};
            SRT, TS, HLS: begin
                case (index)
                    0: header_byte = 8'h47;
                    1: header_byte = {1'b0, end_marker, 1'b0, id[12:8]};
                    2: header_byte = id[7:0];
                    3: header_byte = {2'b00, payload_size == 184 ? 2'b01 : 2'b11, seq_number[3:0]};
                    4: header_byte = 8'd183 - payload_size[7:0];
                    5: header_byte = 0; // Adaptation-field flags.
                    default: header_byte = 8'hff;
                endcase
            end
            RTMP: begin
                case (index)
                    0: header_byte = 8'h06; // Format 0, chunk stream ID 6.
                    1: header_byte = stamp[23:16];
                    2: header_byte = stamp[15:8];
                    3: header_byte = stamp[7:0];
                    4: header_byte = 0;
                    5: header_byte = payload_size[15:8];
                    6: header_byte = payload_size[7:0];
                    7: header_byte = 8'h09; // Video message.
                    8: header_byte = id[7:0]; // Message stream ID is little-endian.
                    9: header_byte = id[15:8];
                    10: header_byte = id[23:16];
                    11: header_byte = id[31:24];
                    default: ;
                endcase
            end
            DASH: begin
                case (index)
                    0: header_byte = box_size[31:24];
                    1: header_byte = box_size[23:16];
                    2: header_byte = box_size[15:8];
                    3: header_byte = box_size[7:0];
                    4: header_byte = "m";
                    5: header_byte = "d";
                    6: header_byte = "a";
                    7: header_byte = "t";
                    default: ;
                endcase
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 0;
            rejected <= 0;
            first_byte <= 0;
            index <= 0;
        end else begin
            rejected <= 0;
            if (request_ready && request_valid) begin
                rejected <= !valid_request;
                active <= valid_request;
                first_byte <= 1;
                selected <= request_mode;
                header_size <= new_header_size;
                index <= 0;
                stride_position <= 0;
                payload_size <= size;
                remaining <= size;
                seq_number <= sequence_number;
                stamp <= timestamp;
                id <= stream_id;
                metadata <= extra;
                line_number <= row;
                line_offset <= offset;
                pt <= payload_type;
                end_marker <= marker;
                fid <= frame_id;
            end else begin
                if (output_valid && output_ready) begin
                    first_byte <= 0;
                    if (in_header)
                        index <= index + 8'd1;
                end
                if (input_valid && input_ready) begin
                    if (selected == NDI)
                        stride_position <= stride_position + 16'd1 == line_offset ?
                                           16'd0 : stride_position + 16'd1;
                    if (selected != NDI || stride_position + 16'd1 == line_offset) begin
                        remaining <= remaining - 16'd1;
                        if (remaining == 1)
                            active <= 0;
                    end
                end
            end
        end
    end
endmodule
