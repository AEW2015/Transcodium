// Schedule fenced Sony surfaces in presentation order and scale them from DDR.
// The caller owns each slot until ordered completion or a rejected descriptor.
module avc_uhd_i420_present (
    input logic clk, reset,
    input logic init_valid,
    output logic init_ready,
    input logic [31:0] init_index,
    input logic surface_valid,
    output logic surface_ready,
    input logic [31:0] surface_index, surface_decode_au,
    input logic [8:0] surface_slot,
    input logic surface_write_error,
    input logic signed [63:0] surface_pts, surface_dts,
    input logic [31:0] surface_duration,
    output logic rejected,
    output logic [8:0] rejected_slot,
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
    typedef struct packed {
        logic [31:0] decode_au;
        logic [8:0] slot;
        logic write_error;
        logic signed [63:0] pts, dts;
        logic [31:0] duration;
    } surface_t;
    surface_t offered, ordered, active, sample_source;
    logic order_init_ready, order_valid, order_ready;
    logic [31:0] order_index, active_index;
    logic scaler_start, scaler_ready, scaler_done, scaler_error;
    logic inflight, write_failure;

    assign offered = '{surface_decode_au, surface_slot, surface_write_error, surface_pts, surface_dts, surface_duration};
    assign init_ready = order_init_ready && !inflight;
    assign write_failure = !inflight && order_valid && ordered.write_error;
    assign scaler_start = !inflight && order_valid && !ordered.write_error;
    assign order_ready = write_failure ? done_ready : scaler_start && scaler_ready;
    assign sample_source = inflight ? active : ordered;
    assign presentation_index = inflight ? active_index : order_index;
    assign {decode_au, leased_slot, pts, dts, duration} =
        {sample_source.decode_au, sample_source.slot, sample_source.pts, sample_source.dts, sample_source.duration};
    assign done_valid = scaler_done || write_failure;
    assign done_error = scaler_done ? scaler_error : write_failure;

    avc_uhd_display_order #(.PAYLOAD_BITS($bits(surface_t))) order_surfaces (
        .clk, .reset, .start_valid(init_valid && init_ready), .start_ready(order_init_ready), .start_index(init_index),
        .in_valid(surface_valid), .in_ready(surface_ready), .in_index(surface_index), .in_payload(offered),
        .rejected, .out_valid(order_valid), .out_ready(order_ready), .out_index(order_index), .out_payload(ordered)
    );
    avc_uhd_i420_scale #(.HANDLE_BITS(1)) scaler (
        .clk, .reset, .start_valid(scaler_start), .start_ready(scaler_ready),
        .surface_base({ordered.slot, 24'd0}), .surface_handle(1'b0),
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
        .scaled_valid, .scaled_ready, .scaled_pixels, .scaled_last,
        .done_valid(scaler_done), .done_ready, .done_error(scaler_error), .done_handle()
    );

    always_ff @(posedge clk) begin
        if (reset) inflight <= 0;
        else begin
            if (surface_valid && surface_ready) rejected_slot <= surface_slot;
            if (scaler_start && scaler_ready) begin
                active <= ordered;
                active_index <= order_index;
                inflight <= 1;
            end else if (scaler_done && done_ready) inflight <= 0;
        end
    end
endmodule
