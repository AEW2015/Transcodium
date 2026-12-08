// Causal predictor edges for one plane of a 960x1080 AV1 camera tile.
module av1_camera_border_store #(
    parameter int SIZE = 32
) (
    input  logic clk, rst, tile_start,
    input  logic request_valid,
    input  logic [4:0] block_x,
    input  logic [5:0] block_y,
    output logic border_valid,
    input  logic border_ready,
    output logic [8*SIZE-1:0] top_border, left_border,
    input  logic recon_fire,
    input  logic [4:0] recon_x, recon_y,
    input  logic [31:0] recon_pixels,
    input  logic recon_last
);
    localparam logic [4:0] CLIPPED_LAST = 5'(SIZE * 3 / 4 - 1);
    localparam logic [4:0] FULL_LAST = 5'(SIZE - 1);
    localparam logic [4:0] LAST_GROUP = 5'(SIZE - 4);
    typedef enum logic [1:0] {WAIT_REQUEST, SEND_BORDER, CAPTURE} state_t;
    state_t state;
    logic [4:0] saved_x, visible_last;
    logic saved_parity, have_above;
    logic [8*SIZE-1:0] above [0:29];
    logic [8*SIZE-1:0] left [0:1];
    logic [8*SIZE-1:0] above_read, assembled_bottom, bottom;
    logic accept_request, visible_bottom, write_above, rightmost_group;
    localparam int ROW_ADDR_BITS = $clog2(SIZE);
    localparam int GROUP_ADDR_BITS = $clog2(SIZE / 4);

    assign accept_request = state == WAIT_REQUEST && request_valid;
    assign border_valid = !rst && state == SEND_BORDER;
    assign top_border = have_above ? above_read : '0;
    assign visible_bottom = state == CAPTURE && recon_fire && recon_y == visible_last;
    assign rightmost_group = recon_x == LAST_GROUP;
    assign write_above = visible_bottom && rightmost_group;
    always_comb begin
        assembled_bottom = bottom;
        assembled_bottom[GROUP_ADDR_BITS'(recon_x >> 2)*32+:32] = recon_pixels;
    end

    // One synchronous read of the edge above this block. Only a completed
    // bottom row writes the RAM. Tile and plane availability come from the
    // current coordinates so the stored data need no bulk initialization.
    always_ff @(posedge clk) begin
        if (accept_request && block_y != 0) above_read <= above[block_x];
        if (write_above) above[saved_x] <= assembled_bottom;
    end

    always_ff @(posedge clk) begin
        if (rst || tile_start) begin
            state <= WAIT_REQUEST;
        end else begin
            case (state)
                WAIT_REQUEST: if (accept_request) begin
                    saved_x <= block_x;
                    saved_parity <= block_y[0];
                    have_above <= block_y != 0;
                    visible_last <= block_y == 6'd33 ? CLIPPED_LAST : FULL_LAST;
                    left_border <= block_x == 0 ? '0 : left[block_y[0]];
                    state <= SEND_BORDER;
                end
                SEND_BORDER: if (border_ready) state <= CAPTURE;
                CAPTURE: if (recon_fire) begin
                    if (visible_bottom) bottom <= assembled_bottom;
                    if (rightmost_group && recon_y <= visible_last) begin
                        left[saved_parity][ROW_ADDR_BITS'(recon_y)*8+:8] <= recon_pixels[31:24];
                        if (recon_y == CLIPPED_LAST && visible_last == CLIPPED_LAST) begin
                            for (int row = SIZE * 3 / 4; row < SIZE; ++row)
                                left[saved_parity][row*8+:8] <= recon_pixels[31:24];
                        end
                    end
                    if (recon_last) state <= WAIT_REQUEST;
                end
                default: state <= WAIT_REQUEST;
            endcase
        end
    end
endmodule
