// Feed tile-local block streams from a visible, packed 1920x1080 NV12 frame.
module av1_camera_nv12_source #(
    parameter bit RIGHT_TILE = 1'b0
) (
    input  logic clk, rst, frame_start,
    input  logic [4:0] block_x,
    input  logic [5:0] block_y,
    input  logic [2:0] pixel_ready,
    output logic [2:0] pixel_valid,
    output logic [31:0] samples[3],
    output logic req_valid,
    input  logic req_ready,
    output logic [21:0] req_address,
    input  logic rsp_valid,
    output logic rsp_ready,
    input  logic [63:0] rsp_data
);
    typedef enum logic [1:0] {SELECT_PLANE, HOLD_REQUEST, WAIT_DATA, LUMA_HIGH} state_t;
    state_t state;
    logic [1:0] turn, selected_plane, candidate_plane, second_plane;
    logic [7:0] cursor[3];
    logic [4:0] source_block_x;
    logic [5:0] source_block_y;
    logic [2:0] plane_complete, requestable;
    logic [10:0] row, column, visible_row;
    logic [21:0] byte_offset, saved_address;
    logic [31:0] saved_luma_high;
    logic pixel_fire, same_leaf;

    function automatic logic [1:0] next_plane(input logic [1:0] plane);
        return plane == 2'd2 ? 2'd0 : plane + 2'd1;
    endfunction

    assign same_leaf = block_x == source_block_x && block_y == source_block_y;
    assign requestable = pixel_ready & ~plane_complete;
    assign second_plane = next_plane(turn);
    assign candidate_plane = requestable[turn] ? turn :
                             requestable[second_plane] ? second_plane : next_plane(second_plane);
    assign req_valid = !rst && (state == HOLD_REQUEST || (state == SELECT_PLANE && same_leaf && |requestable));
    assign req_address = state == HOLD_REQUEST ? saved_address : byte_offset;
    assign rsp_ready = !rst && state == WAIT_DATA && pixel_ready[selected_plane];
    assign pixel_fire = pixel_valid[selected_plane] && pixel_ready[selected_plane];

    always_comb begin
        column = (RIGHT_TILE ? 11'd960 : 11'd0) + (11'(block_x) << 5);
        if (candidate_plane == 0) begin
            row = {block_y, cursor[0][7:3]};
            visible_row = row <= 11'd1079 ? row : 11'd1079;
            column += {6'b0, cursor[0][2:1], 3'b0};
            byte_offset = (22'(visible_row) << 11) - (22'(visible_row) << 7) + 22'(column);
        end else begin
            row = {1'b0, block_y, cursor[candidate_plane][5:2]};
            visible_row = row <= 11'd539 ? row : 11'd539;
            column += {6'b0, cursor[candidate_plane][1:0], 3'b0};
            byte_offset = 22'd2073600 + (22'(visible_row) << 11) - (22'(visible_row) << 7) + 22'(column);
        end
    end

    always_comb begin
        pixel_valid = '0;
        samples[0] = state == LUMA_HIGH ? saved_luma_high : rsp_data[31:0];
        samples[1] = {rsp_data[55:48], rsp_data[39:32], rsp_data[23:16], rsp_data[7:0]};
        samples[2] = {rsp_data[63:56], rsp_data[47:40], rsp_data[31:24], rsp_data[15:8]};
        if (!rst && state == WAIT_DATA) pixel_valid[selected_plane] = rsp_valid;
        if (!rst && state == LUMA_HIGH) pixel_valid[0] = 1'b1;
    end

    always_ff @(posedge clk) begin
        if (rst || frame_start) begin
            state <= SELECT_PLANE;
            turn <= '0;
            selected_plane <= '0;
            cursor <= '{default: '0};
            plane_complete <= '0;
            source_block_x <= '0;
            source_block_y <= '0;
        end else if (state == SELECT_PLANE && !same_leaf) begin
            cursor <= '{default: '0};
            plane_complete <= '0;
            source_block_x <= block_x;
            source_block_y <= block_y;
        end else begin
            case (state)
                SELECT_PLANE: if (req_valid) begin
                    selected_plane <= candidate_plane;
                    saved_address <= byte_offset;
                    state <= req_ready ? WAIT_DATA : HOLD_REQUEST;
                end
                HOLD_REQUEST: if (req_ready) state <= WAIT_DATA;
                WAIT_DATA: if (pixel_fire) begin
                    if (selected_plane == 0) begin
                        saved_luma_high <= rsp_data[63:32];
                        cursor[0] <= cursor[0] + 8'd1;
                        state <= LUMA_HIGH;
                    end else begin
                        cursor[selected_plane] <= {2'b0, (cursor[selected_plane][5:0] + 6'd1)};
                        if (cursor[selected_plane][5:0] == 6'd63) plane_complete[selected_plane] <= 1'b1;
                        turn <= next_plane(selected_plane);
                        state <= SELECT_PLANE;
                    end
                end
                LUMA_HIGH: if (pixel_fire) begin
                    cursor[0] <= cursor[0] + 8'd1;
                    if (cursor[0] == 8'd255) plane_complete[0] <= 1'b1;
                    turn <= 2'd1;
                    state <= SELECT_PLANE;
                end
                default: state <= SELECT_PLANE;
            endcase
        end
    end
endmodule
