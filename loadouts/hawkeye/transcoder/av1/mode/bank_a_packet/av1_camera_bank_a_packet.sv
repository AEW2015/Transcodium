// Same-clock live camera packet with a Bank A surface lifecycle.
module av1_camera_bank_a_packet (
    input  logic clk, rst,
    input  logic frame_start_valid,
    output logic frame_start_ready,
    input  logic [32:0] surface_y, surface_uv,
    input  logic [6:0] order_hint,
    input  logic disable_frame_end_update_cdf,
    input  logic context_update_tile_id,
    input  logic [2:0] loop_filter_sharpness,
    input  logic loop_filter_delta_enabled,

    output logic arvalid,
    input  logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input  logic rvalid,
    output logic rready,
    input  logic [255:0] rdata,
    input  logic [6:0] rid,
    input  logic [1:0] rresp,
    input  logic rlast,

    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic frame_done_valid,
    input  logic frame_done_ready,
    output logic frame_error
);
    typedef enum logic [1:0] {IDLE, ACTIVE, DONE} state_t;
    state_t state;
    logic start, packet_start_ready, packet_done, packet_error;
    logic surface_start_ready, surface_finish_valid, surface_finish_ready, surface_error, release_surface;
    logic [1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_error;
    logic [21:0] req_offset[2];
    logic [63:0] rsp_data[2];

    assign frame_error = packet_error || surface_error || (|(rsp_valid & rsp_error));
    assign frame_start_ready = !rst && state == IDLE && packet_start_ready && surface_start_ready;
    assign start = frame_start_valid && frame_start_ready;
    assign surface_finish_valid = state == ACTIVE && packet_done;
    assign release_surface = surface_finish_valid && surface_finish_ready;
    assign frame_done_valid = !rst && state == DONE;

    av1_camera_buffered_packet packet (
        .clk, .rst, .frame_start_valid(start), .frame_start_ready(packet_start_ready),
        .order_hint, .disable_frame_end_update_cdf, .context_update_tile_id,
        .loop_filter_sharpness, .loop_filter_delta_enabled,
        .mem_req_valid(req_valid), .mem_req_ready(req_ready), .mem_req_address(req_offset),
        .mem_rsp_valid(rsp_valid), .mem_rsp_ready(rsp_ready), .mem_rsp_data(rsp_data),
        .out_valid, .out_ready, .out_byte, .out_last, .frame_done_valid(packet_done),
        .frame_done_ready(release_surface), .frame_error(packet_error)
    );

    av1_camera_axi_lines lines (
        .clk, .rst, .surface_start_valid(start), .surface_start_ready, .surface_y, .surface_uv,
        .surface_finish_valid, .surface_finish_ready, .surface_error,
        .req_valid, .req_ready, .req_offset, .rsp_valid, .rsp_ready, .rsp_data, .rsp_error,
        .arvalid, .arready, .araddr, .arlen, .arid, .rvalid, .rready, .rdata, .rid, .rresp, .rlast
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (start) state <= ACTIVE;
                ACTIVE: if (release_surface) state <= DONE;
                DONE: if (frame_done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
