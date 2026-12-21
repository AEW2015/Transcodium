// Write eight row-aligned Sony VCL surfaces to disjoint ranges of one UHD frame.
// Publish the frame only after every slice writer has retired its DDR responses.
module avc_uhd_i420_slice_writers #(
    parameter int HANDLE_BITS = 16
) (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [32:0] surface_base,
    input logic [HANDLE_BITS-1:0] surface_handle,
    input logic [7:0] chunk_valid, chunk_last, chunk_error,
    output logic [7:0] chunk_ready,
    input logic [7:0][3:0] chunk_index,
    input logic [7:0][511:0] chunk_pixels,
    output logic awvalid,
    input logic awready,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [32:0] done_base,
    output logic [HANDLE_BITS-1:0] done_handle,
    output logic protocol_fault
);
    logic [7:0] lane_start_ready, lane_done_valid, lane_done_error;
    logic [7:0] lane_awvalid, lane_wvalid, lane_bready;
    logic [7:0] lane_chunk_ready;
    logic [7:0][32:0] lane_awaddr;
    logic [7:0][255:0] lane_wdata;
    logic [7:0][31:0] lane_wstrb;
    logic active, started, releasing, locked, aw_sent, w_sent;
    logic valid_bid, accept_aw, accept_w, pair_complete, found;
    logic [2:0] owner, next_owner, candidate;

    assign start_ready = !reset && !active && !protocol_fault && (&lane_start_ready);
    assign started = start_valid && start_ready;
    assign done_valid = !reset && active && !protocol_fault && (&lane_done_valid);
    assign done_error = |lane_done_error;
    assign releasing = done_valid && done_ready;
    assign chunk_ready = protocol_fault ? '0 : lane_chunk_ready;

    assign awvalid = !reset && locked && lane_awvalid[owner];
    assign wvalid = !reset && locked && lane_wvalid[owner];
    assign awaddr = lane_awaddr[owner];
    assign awid = {4'b0, owner};
    assign wdata = lane_wdata[owner];
    assign wstrb = lane_wstrb[owner];
    assign valid_bid = bid[6:3] == 0 && lane_bready[bid[2:0]];
    assign bready = !reset && active && valid_bid;
    assign accept_aw = awvalid && awready;
    assign accept_w = wvalid && wready;
    assign pair_complete = (aw_sent || accept_aw) && (w_sent || accept_w);

    always_comb begin
        found = 0;
        candidate = next_owner;
        for (int offset = 0; offset < 8; offset++) begin
            logic [2:0] lane;
            lane = next_owner + 3'(offset);
            if (!found && (lane_awvalid[lane] || lane_wvalid[lane])) begin
                found = 1;
                candidate = lane;
            end
        end
    end

    for (genvar lane = 0; lane < 8; lane++) begin : slices
        localparam int FIRST_ROW = lane == 0 ? 0 : 16 + 17 * (lane - 1);
        localparam int ROWS = lane == 0 ? 16 : 17;
        avc_uhd_i420_store #(.HANDLE_BITS(HANDLE_BITS), .FIRST_MB_ROW(FIRST_ROW), .MB_ROW_COUNT(ROWS)) store (
            .clk, .reset, .start_valid(started), .start_ready(lane_start_ready[lane]), .surface_base, .surface_handle,
            .chunk_valid(chunk_valid[lane] && !protocol_fault), .chunk_ready(lane_chunk_ready[lane]), .chunk_index(chunk_index[lane]),
            .chunk_pixels(chunk_pixels[lane]), .chunk_last(chunk_last[lane]), .chunk_error(chunk_error[lane]),
            .awvalid(lane_awvalid[lane]), .awready(locked && owner == 3'(lane) && awready),
            .awaddr(lane_awaddr[lane]), .wvalid(lane_wvalid[lane]), .wready(locked && owner == 3'(lane) && wready),
            .wdata(lane_wdata[lane]), .wstrb(lane_wstrb[lane]), .bvalid(bvalid && active && bid == 7'(lane)),
            .bready(lane_bready[lane]), .bresp, .bid(7'b0), .done_valid(lane_done_valid[lane]),
            .done_ready(releasing), .done_error(lane_done_error[lane]), .done_base(), .done_handle());
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            locked <= 0;
            next_owner <= 0;
            protocol_fault <= 0;
        end else begin
            if (started) begin
                active <= 1;
                done_base <= surface_base;
                done_handle <= surface_handle;
            end else if (releasing) active <= 0;
            if (bvalid && (!active || !valid_bid)) protocol_fault <= 1;
            if (!locked && active && found && !protocol_fault) begin
                locked <= 1;
                owner <= candidate;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (locked) begin
                aw_sent <= aw_sent || accept_aw;
                w_sent <= w_sent || accept_w;
                if (pair_complete) begin
                    locked <= 0;
                    next_owner <= owner + 1'b1;
                end
            end
        end
    end
endmodule
