// Read a published UHD I420 surface through the packed box scaler.
// Output stays provisional until the read session and the final scaled sample retire.
module avc_uhd_i420_scale #(
    parameter int HANDLE_BITS = 16
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [32:0] surface_base,
    input logic [HANDLE_BITS-1:0] surface_handle,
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
    output logic [HANDLE_BITS-1:0] done_handle
);
    localparam int FRAME_BYTES = 3840 * 2160 * 3 / 2;
    logic active, launch, in_bounds;
    logic rd_start_ready, rd_valid, rd_ready, rd_last, rd_done, rd_error;
    logic rd_end_received, rd_end_retired, scaled_end_retired, scaler_valid;
    logic [63:0] rd_pixels;
    logic scaled_final_fire;

    assign in_bounds = surface_base[7:0] == 0 &&
                       34'(surface_base) + 34'(FRAME_BYTES) <= (34'd1 << 33);
    assign start_ready = !reset && !active && !done_valid && rd_start_ready;
    assign launch = start_valid && start_ready;
    assign scaled_valid = active && scaler_valid;
    assign scaled_final_fire = scaled_valid && scaled_ready && scaled_last;

    linear_surface_stream_ahead #(.FRAME_BYTES(FRAME_BYTES), .WORD_BYTES(8), .READ_WINDOW(4)) reader (
        .clk, .rst(reset), .start_valid(launch && in_bounds), .start_ready(rd_start_ready), .surface_base,
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rlast, .rready, .rresp, .rid, .rdata,
        .word_valid(rd_valid), .word_last(rd_last), .word_ready(rd_ready), .word(rd_pixels),
        .done_valid(rd_done), .done_error(rd_error), .done_ready(active)
    );
    planar_box2_packed #(.INPUT_BYTES(8)) scaler (
        .clk, .rst(reset || !active), .in_valid(rd_valid && active), .in_ready(rd_ready), .in_pixel(rd_pixels),
        .out_valid(scaler_valid), .out_ready(scaled_ready), .out_pixel(scaled_pixels), .out_last(scaled_last)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            done_valid <= 0;
            done_error <= 0;
        end else begin
            if (done_valid && done_ready) done_valid <= 0;
            if (launch) begin
                active <= in_bounds;
                done_valid <= !in_bounds;
                done_error <= !in_bounds;
                done_handle <= surface_handle;
                {rd_end_received, rd_end_retired, scaled_end_retired} <= '0;
            end else if (active) begin
                if (rd_valid && rd_ready && rd_last) rd_end_received <= 1;
                if (rd_done) rd_end_retired <= 1;
                if (scaled_final_fire) scaled_end_retired <= 1;
                if (rd_done && (rd_error || !rd_end_received)) begin
                    active <= 0;
                    done_valid <= 1;
                    done_error <= 1;
                end else if ((rd_end_retired || rd_done) && (scaled_end_retired || scaled_final_fire)) begin
                    active <= 0;
                    done_valid <= 1;
                end
            end
        end
    end
endmodule
