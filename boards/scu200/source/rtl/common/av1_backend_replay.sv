`timescale 1ns/1ps

// Bench-only AV1 replay. Each DMA input contains a 32-byte descriptor, a
// 32-byte prefix, a 32-byte frame header, and padded 32-bit range commands.
// The upstream encoder supplies syntax. This endpoint emits the AV1 bytes.
module av1_backend_replay #(
    parameter bit PACKED_ULTRARAM = 1
) (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, stream_error
);
    typedef enum logic [3:0] {
        DESCRIPTOR, PREFIX_DATA, HEADER_DATA, START_TILES, COMMANDS, END_TILES,
        WAIT_TILES, OUTPUT_PREFIX, START_FRAME, OUTPUT_FRAME, FAILED
    } state_t;
    state_t state;
    logic [1:0][19:0] records_left;
    logic [255:0] commands, prefix_data, frame_header;
    logic [3:0] buffered;
    logic [5:0] prefix_left;
    logic [7:0] header_bytes, header_left;
    logic [2:0] tile_size_bytes;
    logic [1:0] tile_done, tile_error, tile_ready, finished;
    logic [1:0][17:0] tile_bytes;
    logic [1:0][7:0] tile_data;
    logic [16:0] tile_address;
    logic frame_ready, frame_valid, frame_last, frame_reject, header_ready;
    logic [7:0] frame_data;

    wire [32:0] input_records = {1'b0,in_data[63:32]} + {1'b0,in_data[95:64]};
    wire [20:0] remaining = {1'b0,records_left[0]} + {1'b0,records_left[1]};
    wire [31:0] command = commands[31:0];
    wire lane = command[31];
    wire command_ok = command[30:27] == 0 && command[26:17] <= 512 &&
                      {1'b0,command[16:8]} <= command[26:17] &&
                      command[7:4] <= command[3:0] && records_left[lane] != 0;
    wire input_fire = in_valid && in_ready;
    wire command_fire = state == COMMANDS && buffered != 0 && command_ok && tile_ready[lane];
    wire metadata = state == DESCRIPTOR || state == PREFIX_DATA || state == HEADER_DATA;
    wire descriptor_ok = in_data[31:0] == 32'h31525641 && in_data[63:32] != 0 &&
                         in_data[95:64] != 0 && input_records <= 1048552 &&
                         in_data[103:96] <= 32 && in_data[111:104] != 0 && in_data[111:104] <= 32 &&
                         in_data[114:112] >= 1 && in_data[114:112] <= 4 && in_data[255:116] == 0;

    assign in_ready = !reset && (metadata || (state == COMMANDS && buffered == 0 && remaining != 0));
    assign byte_valid = !reset && (state == OUTPUT_PREFIX || (state == OUTPUT_FRAME && frame_valid));
    assign byte_data = state == OUTPUT_PREFIX ? prefix_data[7:0] : frame_data;
    assign byte_last = state == OUTPUT_FRAME && frame_last;
    assign stream_error = state == FAILED;

    for (genvar i = 0; i < 2; ++i) begin : tiles
        tile_bytes #(.AW(17), .PACKED_ULTRARAM(PACKED_ULTRARAM)) writer (
            .clk, .reset, .start(state == START_TILES), .submit(command_fire && lane == 1'(i)),
            .finish(state == END_TILES && !finished[i] && tile_ready[i]),
            .fl({command[26:17],6'd0}), .fh({1'b0,command[16:8],6'd0}),
            .symbol(command[7:4]), .max_symbol(command[3:0]),
            .ready(tile_ready[i]), .done(tile_done[i]), .error(tile_error[i]),
            .read_address(tile_address), .read_data(tile_data[i]), .size(tile_bytes[i])
        );
    end

    av1_frame_packet packet (
        .clk, .reset, .submit_valid(state == START_FRAME), .submit_ready(frame_ready),
        .header_bytes, .tile_size_bytes, .tile_bytes,
        .header_valid(state == OUTPUT_FRAME && header_left != 0), .header_ready, .header_data(frame_header[7:0]),
        .tile_address, .tile_data, .byte_valid(frame_valid), .byte_last(frame_last),
        .byte_data(frame_data), .byte_ready(state == OUTPUT_FRAME && byte_ready), .reject(frame_reject)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= DESCRIPTOR;
            buffered <= 0;
            finished <= 0;
            keyframe <= 0;
        end else if ((state inside {COMMANDS, END_TILES, WAIT_TILES}) && (|tile_error)) begin
            state <= FAILED;
        end else if (input_fire && (in_data[287:256] != '1 || (metadata && in_last))) begin
            state <= FAILED;
        end else case (state)
            DESCRIPTOR: if (input_fire) begin
                if (!descriptor_ok) state <= FAILED;
                else begin
                    records_left[0] <= in_data[51:32];
                    records_left[1] <= in_data[83:64];
                    prefix_left <= in_data[101:96];
                    header_bytes <= in_data[111:104];
                    header_left <= in_data[111:104];
                    tile_size_bytes <= in_data[114:112];
                    keyframe <= in_data[115];
                    state <= PREFIX_DATA;
                end
            end
            PREFIX_DATA: if (input_fire) begin
                prefix_data <= in_data[255:0];
                state <= HEADER_DATA;
            end
            HEADER_DATA: if (input_fire) begin
                frame_header <= in_data[255:0];
                state <= START_TILES;
            end
            START_TILES: begin
                finished <= 0;
                state <= COMMANDS;
            end
            COMMANDS: if (input_fire) begin
                if (in_last != (remaining <= 8)) state <= FAILED;
                else begin
                    commands <= in_data[255:0];
                    buffered <= remaining < 8 ? 4'(remaining) : 4'd8;
                end
            end else if (buffered != 0 && !command_ok) state <= FAILED;
            else if (command_fire) begin
                commands <= commands >> 32;
                buffered <= buffered - 1'b1;
                records_left[lane] <= records_left[lane] - 1'b1;
                if (remaining == 1) state <= END_TILES;
            end
            END_TILES: begin
                finished <= finished | tile_ready;
                if (&(finished | tile_ready)) state <= WAIT_TILES;
            end
            WAIT_TILES: if (&tile_done) state <= prefix_left != 0 ? OUTPUT_PREFIX : START_FRAME;
            OUTPUT_PREFIX: if (byte_ready) begin
                prefix_data <= prefix_data >> 8;
                prefix_left <= prefix_left - 1'b1;
                if (prefix_left == 1) state <= START_FRAME;
            end
            START_FRAME: if (frame_ready) state <= OUTPUT_FRAME;
            OUTPUT_FRAME: if (frame_reject) state <= FAILED;
            else begin
                if (header_ready && header_left != 0) begin
                    frame_header <= frame_header >> 8;
                    header_left <= header_left - 1'b1;
                end
                if (frame_last && byte_ready) state <= DESCRIPTOR;
            end
            default: ;
        endcase
    end
endmodule
