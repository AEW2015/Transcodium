// Join the eight row-aligned writers to presentation ordering and the scaler.
// A slot is live from start admission through ordered completion or rejection.
module avc_uhd_i420_slice_pipeline (
    input logic clk, reset,
    input logic init_valid,
    output logic init_ready,
    input logic [31:0] init_index,
    input logic start_valid,
    output logic start_ready,
    input logic [31:0] surface_index, surface_decode_au,
    input logic [8:0] surface_slot,
    input logic signed [63:0] surface_pts, surface_dts,
    input logic [31:0] surface_duration,
    input logic [7:0] chunk_valid, chunk_last, chunk_error,
    output logic [7:0] chunk_ready,
    input logic [7:0][3:0] chunk_index,
    input logic [7:0][511:0] chunk_pixels,
    output logic protocol_fault, rejected,
    output logic [8:0] rejected_slot,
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
    output logic arvalid,
    input logic arready,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast,
    output logic rready,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata,
    output logic scaled_valid,
    input logic scaled_ready,
    output logic [15:0] scaled_pixels,
    output logic scaled_last,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [31:0] presentation_index, decode_au,
    output logic [8:0] leased_slot,
    output logic signed [63:0] pts, dts,
    output logic [31:0] duration
);
    logic [511:0] leases;
    logic write_start, write_ready, fenced, fence_ready, write_error;
    logic display_init_ready;
    logic in_window;
    logic [8:0] fenced_slot;
    logic [31:0] next_retirement;
    logic [31:0] pending_index, pending_decode_au, pending_duration;
    logic signed [63:0] pending_pts, pending_dts;

    assign init_ready = display_init_ready && !(|leases) && !reset;
    // Use the conservative eight-rank window through retirement. The actual
    // display queue can be one rank ahead while a picture scales or drains.
    assign in_window = surface_index < next_retirement || surface_index - next_retirement < 32'd8;
    assign start_ready = write_ready && in_window && !leases[surface_slot] && !(init_ready && init_valid);
    assign write_start = start_valid && start_ready;

    avc_uhd_i420_slice_writers #(.HANDLE_BITS(9)) writers (
        .clk, .reset, .start_valid(write_start), .start_ready(write_ready),
        .surface_base({surface_slot, 24'd0}), .surface_handle(surface_slot),
        .chunk_valid, .chunk_last, .chunk_error, .chunk_ready, .chunk_index, .chunk_pixels,
        .awvalid, .awready, .awaddr, .awid, .wvalid, .wready, .wdata, .wstrb, .bvalid, .bready, .bresp, .bid,
        .done_valid(fenced), .done_ready(fence_ready), .done_error(write_error),
        .done_base(), .done_handle(fenced_slot), .protocol_fault
    );

    avc_uhd_i420_present present (
        .clk, .reset, .init_valid(init_valid && init_ready), .init_ready(display_init_ready), .init_index,
        .surface_valid(fenced), .surface_ready(fence_ready), .surface_index(pending_index),
        .surface_decode_au(pending_decode_au), .surface_slot(fenced_slot), .surface_write_error(write_error),
        .surface_pts(pending_pts), .surface_dts(pending_dts), .surface_duration(pending_duration),
        .rejected, .rejected_slot, .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
        .scaled_valid, .scaled_ready, .scaled_pixels, .scaled_last,
        .done_valid, .done_ready, .done_error, .presentation_index, .decode_au, .leased_slot, .pts, .dts, .duration
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            leases <= '0;
            next_retirement <= 0;
        end
        else begin
            if (init_valid && init_ready) next_retirement <= init_index;
            if (write_start) begin
                leases[surface_slot] <= 1;
                pending_index <= surface_index;
                pending_decode_au <= surface_decode_au;
                pending_pts <= surface_pts;
                pending_dts <= surface_dts;
                pending_duration <= surface_duration;
            end
            if (rejected) leases[rejected_slot] <= 0;
            if (done_valid && done_ready) begin
                leases[leased_slot] <= 0;
                next_retirement <= presentation_index + 1'b1;
            end
        end
    end
endmodule
