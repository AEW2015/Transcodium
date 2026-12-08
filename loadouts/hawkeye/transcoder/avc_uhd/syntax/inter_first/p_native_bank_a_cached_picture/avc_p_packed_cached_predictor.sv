// Native unweighted P prediction from a fenced, planar UHD I420 reference slot.
module avc_p_packed_cached_predictor (
    input logic clk, reset,
    input logic reference_valid,
    output logic reference_ready,
    input logic [15:0] reference_handle,
    input logic [31:0] reference_generation,
    input logic [32:0] reference_base,

    input logic start_valid,
    output logic start_ready,
    input logic [15:0] start_handle,
    input logic [31:0] start_generation,
    input logic [11:0] origin_x, origin_y,
    input logic [1:0] partition_shape,
    input logic [3:0][15:0] motion_x_qpel, motion_y_qpel,

    output logic bank_arvalid,
    input logic bank_arready,
    output logic [32:0] bank_araddr,
    input logic bank_rvalid,
    output logic bank_rready,
    input logic [255:0] bank_rdata,
    input logic [1:0] bank_rresp,
    input logic bank_rlast,
    output logic bank_protocol_error,

    output logic fetch_valid, fetch_ready,
    output logic [15:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    output logic fetch_response_valid, fetch_response_ready, fetch_response_error,
    output logic [255:0] fetch_response_data,

    output logic out_valid,
    input logic out_ready,
    output logic [1:0] out_plane,
    output logic [3:0] out_x, out_y,
    output logic [3:0][7:0] out_pixels,
    output logic out_last, out_error
);
    localparam int Y_STRIDE = 3840, C_STRIDE = 1920;
    localparam int Y_BYTES = Y_STRIDE * 2160, C_BYTES = C_STRIDE * 1080;
    localparam int FRAME_BYTES = Y_BYTES + 2 * C_BYTES;
    localparam logic [33:0] BANK_SIZE = 34'd1 << 33;
    logic [15:0] active_handle;
    logic [31:0] active_generation, cache_epoch;
    logic [32:0] active_base, fetch_address;
    logic have_reference, changed, accepted, descriptor_valid, same_reference, rejected;
    logic cache_reference_ready, predictor_idle, predictor_start_ready, predictor_valid;
    logic [1:0] predictor_plane, fetch_status;
    logic [3:0] predictor_x, predictor_y;
    logic [3:0][7:0] predictor_pixels;
    logic predictor_last, predictor_error;

    assign descriptor_valid = reference_base[4:0] == 0 &&
                              {1'b0, reference_base} + 34'(FRAME_BYTES) <= BANK_SIZE;
    assign changed = !have_reference || active_handle != reference_handle ||
                     active_generation != reference_generation || active_base != reference_base;
    assign reference_ready = predictor_idle && !rejected && cache_reference_ready;
    assign accepted = reference_valid && reference_ready;
    assign same_reference = have_reference && start_handle == active_handle && start_generation == active_generation;
    assign start_ready = !reset && !reference_valid && !rejected &&
                         (same_reference ? predictor_start_ready : predictor_idle);

    always_comb begin
        if (fetch_plane == 0)
            fetch_address = active_base + 33'(fetch_y) * 33'(Y_STRIDE) + 33'(fetch_x);
        else
            fetch_address = active_base + 33'(Y_BYTES) + (fetch_plane == 2 ? 33'(C_BYTES) : 33'd0) +
                            33'(fetch_y) * 33'(C_STRIDE) + 33'(fetch_x);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            active_handle <= 0;
            active_generation <= 0;
            active_base <= 0;
            cache_epoch <= 0;
            have_reference <= 0;
            rejected <= 0;
        end else begin
            if (accepted) begin
                active_handle <= reference_handle;
                active_generation <= reference_generation;
                active_base <= reference_base;
                have_reference <= descriptor_valid;
                if (changed) cache_epoch <= cache_epoch + 1'b1;
            end
            if (start_valid && start_ready && !same_reference) rejected <= 1;
            if (rejected && out_ready) rejected <= 0;
        end
    end

    avc_bank_a_reference_cache cache (
        .clk, .reset, .generation_valid(reference_valid && predictor_idle && !rejected),
        .generation_ready(cache_reference_ready), .generation(cache_epoch + 32'(changed)),
        .request_valid(fetch_valid), .request_ready(fetch_ready), .request_address(fetch_address),
        .response_valid(fetch_response_valid), .response_ready(fetch_response_ready),
        .response_data(fetch_response_data), .response_status(fetch_status),
        .bank_arvalid, .bank_arready, .bank_araddr, .bank_rvalid, .bank_rready, .bank_rdata, .bank_rresp, .bank_rlast,
        .protocol_error(bank_protocol_error)
    );
    assign fetch_response_error = fetch_status != 0;

    avc_uhd_inter_p_packed_predict #(.SELECTIVE_TAPS(1'b1), .MAX_OUTSTANDING(4)) predictor (
        .clk, .reset, .invalidate_valid(accepted && changed), .invalidate_ready(predictor_idle),
        .start_valid(start_valid && same_reference && !reference_valid && !rejected), .start_ready(predictor_start_ready),
        .reference_handle(start_handle), .origin_x, .origin_y, .partition_shape, .motion_x_qpel, .motion_y_qpel,
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_data, .fetch_response_error,
        .out_valid(predictor_valid), .out_ready(out_ready && !rejected), .out_plane(predictor_plane),
        .out_x(predictor_x), .out_y(predictor_y), .out_pixels(predictor_pixels),
        .out_last(predictor_last), .out_error(predictor_error)
    );

    assign out_valid = !reset && (rejected || predictor_valid);
    assign out_last = rejected || predictor_last;
    assign out_error = rejected || predictor_error;
    assign {out_plane, out_x, out_y, out_pixels} = rejected ? '0 : {predictor_plane, predictor_x, predictor_y, predictor_pixels};
endmodule
