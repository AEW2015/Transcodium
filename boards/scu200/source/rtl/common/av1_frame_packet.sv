`timescale 1ns/1ps

// Build an AV1 OBU_FRAME from a byte-aligned frame header and two
// independently coded tiles. The caller supplies any preceding OBUs and is
// responsible for signaling matching tile geometry and size width in the header.
module av1_frame_packet #(
    parameter int TILE_ADDRESS_WIDTH = 17,
    parameter int MAX_PACKET_BYTES = 192 * 1024
) (
    input logic clk, reset,
    input logic submit_valid,
    output logic submit_ready,
    input logic [7:0] header_bytes,
    input logic [2:0] tile_size_bytes,
    input logic [1:0][TILE_ADDRESS_WIDTH:0] tile_bytes,
    input logic header_valid,
    output logic header_ready,
    input logic [7:0] header_data,
    output logic [TILE_ADDRESS_WIDTH-1:0] tile_address,
    input logic [1:0][7:0] tile_data,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready,
    output logic reject
);
    typedef enum logic [2:0] {IDLE, START, LENGTH, HEADER, GROUP, TILE_SIZE, TILE_READ, TILE_OUT} state_t;
    state_t state;
    localparam int TILE_CAPACITY = 1 << TILE_ADDRESS_WIDTH;
    logic [31:0] length_left, tile_size_left;
    logic [7:0] header_left;
    logic [2:0] size_bytes_left;
    logic [1:0][TILE_ADDRESS_WIDTH-1:0] last_address;
    logic [TILE_ADDRESS_WIDTH-1:0] address;
    logic select_tile;
    wire [31:0] payload_bytes = 32'(tile_bytes[0]) + 32'(tile_bytes[1]) +
                                32'(header_bytes) + 32'(tile_size_bytes) + 1;
    wire [31:0] length_bytes = payload_bytes < 128 ? 1 :
                               payload_bytes < 16384 ? 2 :
                               payload_bytes < 2097152 ? 3 : 4;
    wire valid_packet = header_bytes != 0 && tile_size_bytes >= 1 && tile_size_bytes <= 4 &&
                        tile_bytes[0] != 0 && tile_bytes[0] <= (TILE_ADDRESS_WIDTH+1)'(TILE_CAPACITY) &&
                        tile_bytes[1] != 0 && tile_bytes[1] <= (TILE_ADDRESS_WIDTH+1)'(TILE_CAPACITY) &&
                        ((32'(tile_bytes[0])-1) >> (8*tile_size_bytes)) == 0 &&
                        payload_bytes + length_bytes + 1 <= MAX_PACKET_BYTES;
    wire last_tile_byte = address == last_address[select_tile];
    wire take = byte_valid && byte_ready;

    assign submit_ready = !reset && state == IDLE;
    assign header_ready = !reset && state == HEADER && byte_ready;
    assign byte_last = byte_valid && state == TILE_OUT && select_tile && last_tile_byte;
    assign tile_address = state == TILE_OUT && take ?
                          (last_tile_byte ? '0 : address + 1'b1) : address;
    assign byte_valid = !reset && state != IDLE && state != TILE_READ &&
                        (state != HEADER || header_valid);
    always_comb begin
        case (state)
            START: byte_data = 8'h32;
            LENGTH: byte_data = {|length_left[31:7], length_left[6:0]};
            HEADER: byte_data = header_data;
            TILE_SIZE: byte_data = tile_size_left[7:0];
            TILE_OUT: byte_data = tile_data[select_tile];
            default: byte_data = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            reject <= 0;
            address <= 0;
        end else case (state)
            IDLE: if (submit_valid) begin
                reject <= !valid_packet;
                if (valid_packet) begin
                    length_left <= payload_bytes;
                    tile_size_left <= 32'(tile_bytes[0]) - 1;
                    header_left <= header_bytes;
                    size_bytes_left <= tile_size_bytes;
                    last_address[0] <= TILE_ADDRESS_WIDTH'(tile_bytes[0] - 1'b1);
                    last_address[1] <= TILE_ADDRESS_WIDTH'(tile_bytes[1] - 1'b1);
                    state <= START;
                end
            end
            START: if (take) state <= LENGTH;
            LENGTH: if (take) begin
                length_left <= length_left >> 7;
                if (!(|length_left[31:7])) state <= HEADER;
            end
            HEADER: if (take) begin
                header_left <= header_left - 1'b1;
                if (header_left == 1) state <= GROUP;
            end
            GROUP: if (take) state <= TILE_SIZE;
            TILE_SIZE: if (take) begin
                tile_size_left <= tile_size_left >> 8;
                size_bytes_left <= size_bytes_left - 1'b1;
                if (size_bytes_left == 1) begin
                    address <= 0;
                    select_tile <= 0;
                    state <= TILE_READ;
                end
            end
            TILE_READ: state <= TILE_OUT;
            TILE_OUT: if (take) begin
                if (last_tile_byte) begin
                    address <= 0;
                    select_tile <= 1;
                    if (select_tile) state <= IDLE;
                end else address <= address + 1'b1;
            end
            default: state <= IDLE;
        endcase
    end
endmodule
