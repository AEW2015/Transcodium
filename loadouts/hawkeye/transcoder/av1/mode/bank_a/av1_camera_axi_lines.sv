// Map the two camera tile readers' packed NV12 offsets to one Bank A AXI lane.
module av1_camera_axi_lines #(
    parameter logic [6:0] READ_ID = 7'd2
) (
    input  logic clk, rst,
    input  logic surface_start_valid,
    output logic surface_start_ready,
    input  logic [32:0] surface_y, surface_uv,
    input  logic surface_finish_valid,
    output logic surface_finish_ready,
    output logic surface_error,

    input  logic [1:0] req_valid,
    output logic [1:0] req_ready,
    input  logic [21:0] req_offset[2],
    output logic [1:0] rsp_valid,
    input  logic [1:0] rsp_ready,
    output logic [63:0] rsp_data[2],
    output logic [1:0] rsp_error,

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
    input  logic rlast
);
    localparam logic [21:0] UV_OFFSET = 22'd2073600;
    localparam logic [21:0] END_OFFSET = 22'd3110400;
    localparam logic [27:0] Y_LINES = 28'(UV_OFFSET[21:5]);
    localparam logic [27:0] UV_LINES = 28'(END_OFFSET[21:5]) - Y_LINES;
    localparam logic [27:0] LAST_Y_BASE = 28'hfffffff - (Y_LINES - 1'b1);
    localparam logic [27:0] LAST_UV_BASE = 28'hfffffff - (UV_LINES - 1'b1);
    typedef enum logic [1:0] {FREE, LOOKUP, MISS, RESPONSE} port_state_t;
    typedef enum logic [1:0] {SELECT, OFFER, RETURN, DRAIN} axi_state_t;
    port_state_t port_state[2];
    axi_state_t axi_state;
    logic active, owner, prefer_second, bad_surface;
    logic [27:0] y_base, uv_base;
    logic [27:0] pending_line[2];
    logic [1:0] pending_word[2];
    logic [1:0] pending_chroma;
    logic [1:0] cache_valid[2];
    logic [27:0] cache_tag[2][2];
    logic [255:0] cache_line[2][2];
    logic [1:0] miss_ready;
    logic selected;
    logic invalid_surface;
    logic select_owner, return_beat, return_error, return_complete;

    assign invalid_surface = (|{surface_y[4:0], surface_uv[4:0]}) ||
                             surface_y[32:5] > LAST_Y_BASE || surface_uv[32:5] > LAST_UV_BASE;
    assign surface_start_ready = !rst && !active;
    assign surface_finish_ready = !rst && active && axi_state == SELECT &&
                                  port_state[0] == FREE && port_state[1] == FREE;
    assign miss_ready = {port_state[1] == MISS, port_state[0] == MISS};
    assign selected = miss_ready[1] && (!miss_ready[0] || prefer_second);
    assign select_owner = axi_state == SELECT && (|miss_ready);
    assign arvalid = !rst && axi_state == OFFER;
    assign araddr = {pending_line[owner], 5'd0};
    assign arlen = 0;
    assign arid = READ_ID;
    assign rready = !rst && (axi_state == RETURN || axi_state == DRAIN);
    assign return_beat = rvalid && rready;
    assign return_error = axi_state == DRAIN || rid != READ_ID || rresp != 0;
    assign return_complete = return_beat && rlast;

    always_ff @(posedge clk) begin
        if (rst) begin
            active <= 0;
            axi_state <= SELECT;
            owner <= 0;
            prefer_second <= 0;
            bad_surface <= 0;
            surface_error <= 0;
        end else begin
            if (surface_start_valid && surface_start_ready) begin
                active <= 1;
                bad_surface <= invalid_surface;
                surface_error <= invalid_surface;
                y_base <= surface_y[32:5];
                uv_base <= surface_uv[32:5];
            end
            if (surface_finish_valid && surface_finish_ready) active <= 0;
            if ((return_beat && (!rlast || return_error)) || (|(rsp_valid & rsp_error)))
                surface_error <= 1;

            case (axi_state)
                SELECT: if (select_owner) begin
                    owner <= selected;
                    axi_state <= OFFER;
                end
                OFFER: if (arready) axi_state <= RETURN;
                RETURN: if (return_beat) axi_state <= rlast ? SELECT : DRAIN;
                DRAIN: if (return_complete) axi_state <= SELECT;
                default: axi_state <= SELECT;
            endcase
            if (return_complete) prefer_second <= !owner;
        end
    end

    for (genvar port = 0; port < 2; ++port) begin : reader
        logic chroma, invalid_req, cache_hit;
        logic [21:0] plane_offset;
        assign chroma = req_offset[port] >= UV_OFFSET;
        assign plane_offset = chroma ? req_offset[port] - UV_OFFSET : req_offset[port];
        assign invalid_req = bad_surface || req_offset[port] >= END_OFFSET || (|plane_offset[2:0]);
        assign cache_hit = cache_valid[port][pending_chroma[port]] &&
                           cache_tag[port][pending_chroma[port]] == pending_line[port];
        assign req_ready[port] = !rst && active && !surface_finish_valid && port_state[port] == FREE;
        assign rsp_valid[port] = !rst && port_state[port] == RESPONSE;

        always_ff @(posedge clk) begin
            if (rst || (surface_start_valid && surface_start_ready)) begin
                port_state[port] <= FREE;
                cache_valid[port] <= 0;
                rsp_error[port] <= 0;
            end else case (port_state[port])
                FREE: if (req_valid[port] && req_ready[port]) begin
                    pending_line[port] <= (chroma ? uv_base : y_base) + 28'(plane_offset[21:5]);
                    pending_word[port] <= plane_offset[4:3];
                    pending_chroma[port] <= chroma;
                    rsp_error[port] <= invalid_req;
                    if (invalid_req) rsp_data[port] <= 0;
                    port_state[port] <= invalid_req ? RESPONSE : LOOKUP;
                end
                LOOKUP: begin
                    if (cache_hit)
                        rsp_data[port] <= cache_line[port][pending_chroma[port]][pending_word[port]*64 +: 64];
                    port_state[port] <= cache_hit ? RESPONSE : MISS;
                end
                MISS: if (return_complete && owner == 1'(port)) begin
                    rsp_error[port] <= return_error;
                    rsp_data[port] <= return_error ? 64'd0 : rdata[pending_word[port]*64 +: 64];
                    if (!return_error) begin
                        cache_valid[port][pending_chroma[port]] <= 1;
                        cache_tag[port][pending_chroma[port]] <= pending_line[port];
                        cache_line[port][pending_chroma[port]] <= rdata;
                    end
                    port_state[port] <= RESPONSE;
                end
                RESPONSE: if (rsp_ready[port]) port_state[port] <= FREE;
                default: port_state[port] <= FREE;
            endcase
        end
    end
endmodule
