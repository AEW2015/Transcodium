`timescale 1ns/1ps

// Append the encoded frame's fenced source surface and a self-describing
// footer to the encoder byte stream. One bounded AXI burst is outstanding at a time.
module av1_paired_source_output #(
    parameter bit PAIR_METADATA = 0,
    parameter int RESULT_WIDTH = 8,
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1088,
    parameter int VISIBLE_HEIGHT = 1080,
    parameter int Y_PITCH = 2048,
    parameter int C_PITCH = 1024
) (
    input logic clk, reset, abort,
    input logic encoded_valid, encoded_last, encoded_key,
    input logic [7:0] encoded_data,
    output logic encoded_ready,
    input logic picture_valid, picture_good,
    output logic picture_ready,
    input logic [63:0] picture_base, picture_frame_id, picture_capture_ticks,
    output logic capture_retire,
    output logic byte_valid, byte_last, byte_key,
    output logic [RESULT_WIDTH-1:0] byte_data,
    input logic byte_ready,
    output logic read_owner, read_idle, error,
    output logic arvalid,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    input logic arready,
    input logic rvalid, rlast,
    input logic [255:0] rdata,
    input logic [1:0] rresp,
    output logic rready
);
    localparam int RAW_BYTES = WIDTH * HEIGHT * 3 / 2;
    localparam int U_OFFSET = Y_PITCH * HEIGHT;
    localparam int V_OFFSET = U_OFFSET + C_PITCH * HEIGHT / 2;
    typedef enum logic [2:0] {ENCODED, WAIT_PICTURE, READ_REQUEST, READ_WAIT,
                              EMIT_BEAT, FOOTER, RETIRE, ABORT_READ} state_t;
    state_t state;
    logic [31:0] encoded_bytes;
    logic [1:0] plane;
    logic [10:0] row, column;
    logic [4:0] byte_index;
    logic [5:0] footer_index;
    logic [63:0] frame_id, capture_ticks;
    // Burst staging removes per-beat AXI round trips while retaining the
    // existing byte-stream interface and a bounded amount of storage.
    logic [255:0] burst_data [0:3];
    logic [4:0] burst_count, burst_received, burst_emitted;
    wire [11:0] row_remaining = (plane == 0 ? 12'(WIDTH) : 12'(WIDTH/2)) - {1'b0, column};
    wire [4:0] row_burst_count = row_remaining >= 128 ? 5'd4 : 5'(row_remaining >> 5);
    // AXI INCR bursts must not cross a 4 KiB boundary.
    wire [7:0] boundary_beats = 8'((13'd4096 - {1'b0, araddr[11:0]}) >> 5);
    wire [4:0] next_burst_count = boundary_beats < row_burst_count ?
                                  5'(boundary_beats) : row_burst_count;
    logic [63:0] source_base;
    logic key;
    wire last_column = {1'b0, column} + (12'(burst_count) << 5) ==
                       (plane == 0 ? 12'(WIDTH) : 12'(WIDTH/2));
    wire last_row = row == (plane == 0 ? 11'(HEIGHT - 1) : 11'(HEIGHT/2 - 1));
    wire [255:0] footer = {64'd0, 16'd0, 16'(HEIGHT), 16'(VISIBLE_HEIGHT), 16'(WIDTH),
                           32'(RAW_BYTES), encoded_bytes, 16'd32, 16'd1, 32'h32525043};

    wire [511:0] footer_v3 = {64'd0, 16'd0, 16'(HEIGHT), 16'(VISIBLE_HEIGHT), 16'(WIDTH),
                              32'(RAW_BYTES), encoded_bytes, 16'd64, 16'd3, 32'h33525043,
                              96'd0, 32'd187500000, capture_ticks, frame_id};

    initial if (WIDTH < 64 || WIDTH % 64 != 0 || HEIGHT < 2 || HEIGHT % 2 != 0 ||
                Y_PITCH < WIDTH || C_PITCH < WIDTH/2 || Y_PITCH % 32 || C_PITCH % 32)
        $fatal(1, "Invalid paired source geometry");

    assign read_owner = state == READ_REQUEST || state == READ_WAIT ||
                        state == EMIT_BEAT || state == ABORT_READ;
    wire burst_inflight = (state == READ_WAIT || state == EMIT_BEAT) && burst_received < burst_count;
    assign read_idle = !burst_inflight && state != ABORT_READ;
    assign arvalid = !abort && state == READ_REQUEST;
    assign arlen = 8'(next_burst_count - 1'b1);
    assign araddr = source_base + (plane == 0 ? 64'(row) * Y_PITCH :
                                   (plane == 1 ? 64'(U_OFFSET) : 64'(V_OFFSET)) +
                                   64'(row) * C_PITCH) + 64'(column);
    assign rready = state == ABORT_READ || (burst_inflight && !abort);
    assign encoded_ready = !abort && state == ENCODED && byte_ready;
    assign byte_valid = !abort && ((state == ENCODED && encoded_valid) ||
                                   (state == EMIT_BEAT && burst_emitted < burst_received) || state == FOOTER);
    if (RESULT_WIDTH == 68) begin : wide_result
        wire [63:0] payload = state == ENCODED ? {56'd0, encoded_data} :
            state == EMIT_BEAT ? burst_data[burst_emitted[1:0]][8*byte_index+:64] :
            (PAIR_METADATA ? footer_v3[8*footer_index+:64] : footer[8*footer_index[4:0]+:64]);
        assign byte_data = {state == ENCODED ? 4'd1 : 4'd8, payload};
    end else begin : byte_result
        assign byte_data = state == ENCODED ? encoded_data :
            state == EMIT_BEAT ? burst_data[burst_emitted[1:0]][8*byte_index+:8] :
            (PAIR_METADATA ? footer_v3[8*footer_index+:8] : footer[8*footer_index[4:0]+:8]);
    end
    initial if (RESULT_WIDTH != 8 && RESULT_WIDTH != 68)
        $fatal(1, "RESULT_WIDTH must be 8 or 68");
    assign byte_last = state == FOOTER && footer_index ==
        (PAIR_METADATA ? (RESULT_WIDTH == 68 ? 6'd56 : 6'd63) :
                         (RESULT_WIDTH == 68 ? 6'd24 : 6'd31));
    assign byte_key = state == ENCODED ? encoded_key : key;
    assign picture_ready = !abort && state == RETIRE;
    assign capture_retire = picture_valid && picture_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= ENCODED;
            encoded_bytes <= 0;
            error <= 0;
        end else if (abort) begin
            error <= 0;
            encoded_bytes <= 0;
            if (burst_inflight || state == ABORT_READ) begin
                if (rvalid && rready && rlast) state <= ENCODED;
                else state <= ABORT_READ;
            end else state <= ENCODED;
        end else begin
            case (state)
                ENCODED: if (encoded_valid && encoded_ready) begin
                    encoded_bytes <= encoded_bytes + 1;
                    key <= encoded_key;
                    if (encoded_last) state <= WAIT_PICTURE;
                end
                WAIT_PICTURE: if (picture_valid) begin
                    if (!picture_good) error <= 1;
                    else begin
                        source_base <= picture_base;
                        frame_id <= picture_frame_id;
                        capture_ticks <= picture_capture_ticks;
                        plane <= 0;
                        row <= 0;
                        column <= 0;
                        state <= READ_REQUEST;
                    end
                end
                READ_REQUEST: if (arready) begin
                    burst_count <= next_burst_count;
                    burst_received <= 0;
                    state <= READ_WAIT;
                end
                READ_WAIT, EMIT_BEAT: begin
                    if (rvalid && rready) begin
                        burst_data[burst_received[1:0]] <= rdata;
                        burst_received <= burst_received + 1'b1;
                        if (rresp != 0 || (rlast != (burst_received + 1'b1 == burst_count)))
                            error <= 1;
                        if (state == READ_WAIT) begin
                            byte_index <= 0;
                            burst_emitted <= 0;
                            state <= EMIT_BEAT;
                        end
                    end
                    if (state == EMIT_BEAT && byte_valid && byte_ready) begin
                    if (byte_index != (RESULT_WIDTH == 68 ? 5'd24 : 5'd31))
                        byte_index <= byte_index + (RESULT_WIDTH == 68 ? 5'd8 : 5'd1);
                    else if (burst_emitted + 1'b1 != burst_count) begin
                        byte_index <= 0;
                        burst_emitted <= burst_emitted + 1'b1;
                    end else if (!last_column) begin
                        column <= column + (11'(burst_count) << 5);
                        state <= READ_REQUEST;
                    end else if (!last_row) begin
                        column <= 0;
                        row <= row + 1'b1;
                        state <= READ_REQUEST;
                    end else if (plane != 2) begin
                        column <= 0;
                        row <= 0;
                        plane <= plane + 1'b1;
                        state <= READ_REQUEST;
                    end else begin
                        footer_index <= 0;
                        state <= FOOTER;
                    end
                    end
                end
                FOOTER: if (byte_ready) begin
                    if (byte_last) state <= RETIRE;
                    else footer_index <= footer_index + (RESULT_WIDTH == 68 ? 6'd8 : 6'd1);
                end
                RETIRE: if (picture_valid) begin
                    encoded_bytes <= 0;
                    state <= ENCODED;
                end
                ABORT_READ: if (rvalid && rready && rlast) state <= ENCODED;
                default: state <= ENCODED;
            endcase
        end
    end
endmodule
