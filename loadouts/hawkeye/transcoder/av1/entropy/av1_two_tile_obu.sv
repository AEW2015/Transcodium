// Assemble one low-overhead AV1 frame OBU from a frame prefix and two finished tiles.
module av1_two_tile_obu #(
    parameter int FRAME_CAPACITY = 65536,
    parameter int TILE_CAPACITY = 32768
) (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [7:0] prefix_bytes,
    input  logic [15:0] tile0_bytes, tile1_bytes,
    input  logic prefix_valid,
    output logic prefix_ready,
    input  logic [7:0] prefix_byte,
    input  logic tile0_valid,
    output logic tile0_ready,
    input  logic [7:0] tile0_byte,
    input  logic tile0_last,
    input  logic tile1_valid,
    output logic tile1_ready,
    input  logic [7:0] tile1_byte,
    input  logic tile1_last,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic done_valid,
    input  logic done_ready,
    output logic frame_error
);
    typedef enum logic [3:0] {IDLE, START_BYTE, OBU_LENGTH, FRAME_PREFIX, TILE_LENGTH_LO,
        TILE_LENGTH_HI, TILE0, TILE1, DONE} state_t;
    state_t state;
    logic [17:0] length, payload_bytes, packet_bytes;
    logic [7:0] prefix_remaining;
    logic [15:0] size0_minus_one, size1, tile_remaining;
    logic data_ready, last_expected;

    assign payload_bytes = {2'b0, tile0_bytes} + {2'b0, tile1_bytes} + {10'b0, prefix_bytes} + 18'd2;
    assign packet_bytes = payload_bytes + (payload_bytes < 128 ? 18'd2 : payload_bytes < 16384 ? 18'd3 : 18'd4);
    assign start_ready = !rst && state == IDLE;
    assign done_valid = !rst && state == DONE;
    assign data_ready = !rst && out_ready;
    assign prefix_ready = state == FRAME_PREFIX && data_ready;
    assign tile0_ready = state == TILE0 && data_ready;
    assign tile1_ready = state == TILE1 && data_ready;
    assign last_expected = tile_remaining == 1;
    assign out_last = out_valid && state == TILE1 && last_expected && tile1_last;

    always_comb begin
        out_valid = !rst;
        out_byte = 0;
        case (state)
            START_BYTE: out_byte = 8'h32;
            OBU_LENGTH: out_byte = {length >= 128, length[6:0]};
            FRAME_PREFIX: begin
                out_valid = !rst && prefix_valid;
                out_byte = prefix_byte;
            end
            TILE_LENGTH_LO: out_byte = size0_minus_one[7:0];
            TILE_LENGTH_HI: out_byte = size0_minus_one[15:8];
            TILE0: begin
                out_valid = !rst && tile0_valid;
                out_byte = tile0_byte;
            end
            TILE1: begin
                out_valid = !rst && tile1_valid;
                out_byte = tile1_byte;
            end
            default: out_valid = 0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            frame_error <= 0;
        end else if (state == IDLE && start_valid) begin
            length <= payload_bytes;
            prefix_remaining <= prefix_bytes;
            size0_minus_one <= tile0_bytes - 16'd1;
            size1 <= tile1_bytes;
            tile_remaining <= tile0_bytes;
            if (prefix_bytes == 0 || tile0_bytes == 0 || tile1_bytes == 0 ||
                {2'b0, tile0_bytes} > 18'(TILE_CAPACITY) || {2'b0, tile1_bytes} > 18'(TILE_CAPACITY) ||
                packet_bytes > 18'(FRAME_CAPACITY)) begin
                frame_error <= 1;
                state <= DONE;
            end else begin
                frame_error <= 0;
                state <= START_BYTE;
            end
        end else if (out_valid && data_ready) begin
            case (state)
                START_BYTE: state <= OBU_LENGTH;
                OBU_LENGTH: begin
                    length <= length >> 7;
                    if (length < 128) state <= FRAME_PREFIX;
                end
                FRAME_PREFIX: begin
                    prefix_remaining <= prefix_remaining - 1'b1;
                    if (prefix_remaining == 1) state <= TILE_LENGTH_LO;
                end
                TILE_LENGTH_LO: state <= TILE_LENGTH_HI;
                TILE_LENGTH_HI: state <= TILE0;
                TILE0: begin
                    tile_remaining <= last_expected ? size1 : tile_remaining - 1'b1;
                    if (tile0_last != last_expected) begin
                        frame_error <= 1;
                        state <= DONE;
                    end else if (last_expected) state <= TILE1;
                end
                TILE1: begin
                    tile_remaining <= tile_remaining - 1'b1;
                    if (tile1_last != last_expected || last_expected) begin
                        frame_error <= tile1_last != last_expected;
                        state <= DONE;
                    end
                end
                default: state <= IDLE;
            endcase
        end else if (state == DONE && done_ready) begin
            state <= IDLE;
        end
    end
endmodule
