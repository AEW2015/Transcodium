// Eight native Sony IDR slice surfaces sharing one fenced Bank A write port.
module avc_uhd_au0_picture_surface (
    input logic clk, reset, memory_idle,
    input logic start_valid,
    output logic start_ready,
    input logic [31:0] current_epoch,
    input logic [32:0] surface_base,
    input logic [15:0] surface_handle,

    input logic [7:0][31:0] decoder_epoch,
    input logic [7:0] pixels_valid,
    output logic [7:0] pixels_ready,
    input logic [7:0][15:0] pixels_address,
    input logic [7:0][1:0] pixels_plane,
    input logic [7:0][3:0] pixels_x, pixels_y,
    input logic [7:0] pixels_size8,
    input logic [7:0][511:0] pixels,
    input logic [7:0] pixels_last, pixels_error,
    input logic [7:0] decoder_done_valid, decoder_done_error, decoder_positive_end,
    output logic [7:0] decoder_done_ready,
    input logic [7:0][15:0] decoder_first_mb, decoder_last_mb,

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

    output logic busy, protocol_fault,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [31:0] done_epoch,
    output logic [32:0] done_base,
    output logic [15:0] done_handle,
    output logic [7:0] retired_slices
);
    logic [7:0] lane_start_ready, lane_done_valid, lane_done_error, lane_retire;
    logic [7:0] lane_awvalid, lane_wvalid, lane_bready, lane_pixels_ready, lane_decoder_ready;
    logic [7:0][32:0] lane_awaddr;
    logic [7:0][255:0] lane_wdata;
    logic [7:0][31:0] lane_wstrb;
    logic invalidated, slice_error;
    logic locked, aw_sent, w_sent, found;
    logic [2:0] owner, next_owner, candidate;

    wire epoch_changed = current_epoch != done_epoch;
    wire canceled = invalidated || epoch_changed;
    wire receiver_live = !reset && busy;
    wire started = start_valid && start_ready;
    wire valid_bid = busy && bid[6:3] == done_epoch[3:0] && lane_bready[bid[2:0]];
    wire stray_b = bvalid && !valid_bid;
    wire take_aw = awvalid && awready;
    wire take_w = wvalid && wready;
    wire pair_complete = (aw_sent || take_aw) && (w_sent || take_w);
    wire all_retired = &retired_slices;

    // The bridge confirms no commands or returns survive into a new lease,
    // including after reset and across the four-bit AXI epoch tag wrap.
    assign start_ready = !reset && !busy && !protocol_fault && !bvalid && memory_idle && (&lane_start_ready);
    assign lane_retire = lane_done_valid & ~retired_slices & {8{receiver_live}};
    assign done_valid = receiver_live && all_retired && !canceled;
    assign done_error = slice_error || protocol_fault || stray_b;

    assign awvalid = receiver_live && locked && lane_awvalid[owner];
    assign wvalid = receiver_live && locked && lane_wvalid[owner];
    assign awaddr = lane_awaddr[owner];
    assign awid = {done_epoch[3:0], owner};
    assign wdata = lane_wdata[owner];
    assign wstrb = lane_wstrb[owner];
    // An unowned or stale B never releases a writer credit. Consume it so
    // queued valid responses can still drain, and quarantine the port.
    assign bready = !reset;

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
        localparam logic [15:0] FIRST_MB = 16'(240 * FIRST_ROW);
        localparam logic [15:0] LAST_MB = 16'(240 * (FIRST_ROW + ROWS) - 1);
        wire matching_epoch = decoder_epoch[lane] == done_epoch;
        wire wrong_boundary = decoder_first_mb[lane] != FIRST_MB || decoder_last_mb[lane] != LAST_MB;
        logic [32:0] reported_base;
        logic [15:0] reported_handle;
        logic reported_error;

        // Stale decoder events are consumed without authorizing a write or
        // completing a lane. Each current decoder owns just its fixed band.
        assign pixels_ready[lane] = receiver_live && (!matching_epoch || lane_pixels_ready[lane]);
        assign decoder_done_ready[lane] = receiver_live && (!matching_epoch || lane_decoder_ready[lane]);
        assign lane_done_error[lane] = reported_error || reported_base != done_base || reported_handle != done_handle;

        avc_uhd_au0_surface #(.FIRST_MB_ROW(FIRST_ROW), .MB_ROW_COUNT(ROWS)) writer (
            .clk, .reset, .start_valid(started), .start_ready(lane_start_ready[lane]), .surface_base, .surface_handle,
            .pixels_valid(receiver_live && matching_epoch && pixels_valid[lane]), .pixels_ready(lane_pixels_ready[lane]),
            .pixels_address(pixels_address[lane]), .pixels_plane(pixels_plane[lane]), .pixels_x(pixels_x[lane]),
            .pixels_y(pixels_y[lane]), .pixels_size8(pixels_size8[lane]), .pixels(pixels[lane]),
            .pixels_last(pixels_last[lane]), .pixels_error(pixels_error[lane]),
            .decoder_done_valid(receiver_live && matching_epoch && decoder_done_valid[lane]),
            .decoder_done_error(decoder_done_error[lane] || wrong_boundary), .decoder_positive_end(decoder_positive_end[lane]),
            .decoder_done_ready(lane_decoder_ready[lane]),
            .awvalid(lane_awvalid[lane]), .awready(locked && owner == 3'(lane) && awready), .awaddr(lane_awaddr[lane]),
            .wvalid(lane_wvalid[lane]), .wready(locked && owner == 3'(lane) && wready),
            .wdata(lane_wdata[lane]), .wstrb(lane_wstrb[lane]), .bvalid(bvalid && valid_bid && bid[2:0] == 3'(lane)),
            .bready(lane_bready[lane]), .bresp, .bid(7'b0),
            .done_valid(lane_done_valid[lane]), .done_ready(lane_retire[lane]),
            .done_error(reported_error), .done_base(reported_base), .done_handle(reported_handle), .writer_done_valid()
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            busy <= 0;
            invalidated <= 0;
            slice_error <= 0;
            retired_slices <= 0;
            protocol_fault <= 0;
            locked <= 0;
            next_owner <= 0;
        end else begin
            if (started) begin
                busy <= 1;
                invalidated <= 0;
                slice_error <= 0;
                retired_slices <= 0;
                done_epoch <= current_epoch;
                done_base <= surface_base;
                done_handle <= surface_handle;
            end else if (busy) begin
                retired_slices <= retired_slices | lane_retire;
                slice_error <= slice_error || (|(lane_retire & lane_done_error));
                invalidated <= canceled;
                if (all_retired && (canceled || done_ready)) busy <= 0;
            end
            if (stray_b) protocol_fault <= 1;
            if (!locked && busy && found) begin
                locked <= 1;
                owner <= candidate;
                aw_sent <= 0;
                w_sent <= 0;
            end else if (locked) begin
                aw_sent <= aw_sent || take_aw;
                w_sent <= w_sent || take_w;
                if (pair_complete) begin
                    locked <= 0;
                    next_owner <= owner + 1'b1;
                end
            end
        end
    end
endmodule
