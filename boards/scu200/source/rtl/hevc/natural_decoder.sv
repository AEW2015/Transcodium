`timescale 1ns/1ps

// One 3840x2160 Annex B IDR access unit per reset. Each independently
// backpressured plane emits four adjacent samples at absolute plane coordinates.
// Pixels are provisional until the packet's successful result. On rejection
// an exposed stalled beat is still delivered; the remaining pixels are dropped.
module hevc_natural_decoder #(
    parameter int ROOTS = 8160,
    parameter int QUEUE_DEPTH = 256,
    parameter bit PRELOAD_RESIDUAL_CONTEXTS = 0,
    parameter bit PRELOAD_SYNTAX_CONTEXTS = 0,
    parameter bit PREPARE_RESIDUAL_GROUP_CONTEXTS = 0
) (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    output logic [2:0] pixel_valid, pixel_last,
    input logic [2:0] pixel_ready,
    output logic [2:0][12:0] pixel_x, pixel_y,
    output logic [2:0][31:0] pixel,
    output logic result_valid, result_supported, malformed,
    input logic result_ready
);
    localparam int FRAME_CTUS = 8160;
    localparam int PENDING_BITS = $clog2(QUEUE_DEPTH+3);
    logic syntax_in_ready, syntax_result_valid, syntax_supported, syntax_malformed;
    logic vcl_start, idr_start, au_end, saw_idr, packet_closed, framing_done;
    logic syntax_accepted, packet_error, rejected, reported;
    logic coeff_valid, coeff_ready, coeff_tu_done, tu_valid, tu_ready, tu_coded;
    logic [1:0] coeff_component, tu_component;
    logic [2:0] tu_log2_size;
    logic [4:0] coeff_x, coeff_y;
    logic signed [15:0] coeff_level;
    logic [12:0] tu_x, tu_y;
    logic [5:0] tu_mode, slice_qp;
    logic [2:0] desc_ready, levels_ready, busy, stalled;
    // A malformed final header can leave the framer idle without an RBSP end transfer.
    wire framing_complete = framing_done || (packet_error && syntax_in_ready);
    wire reject_now = syntax_malformed || (syntax_result_valid && !syntax_supported) ||
                      (vcl_start && (!idr_start || saw_idr)) || (framing_done && !saw_idr);

    if (ROOTS < 1 || ROOTS > FRAME_CTUS ||
        (QUEUE_DEPTH != 0 && (QUEUE_DEPTH < 2 || (QUEUE_DEPTH & (QUEUE_DEPTH-1)) != 0))) begin : invalid_parameters
        initial $error("ROOTS must be in 1..8160; QUEUE_DEPTH must be zero or a power of two >= 2");
    end

    assign in_ready = !reset && !packet_closed && syntax_in_ready;
    assign tu_ready = rejected || (tu_component < 3 && desc_ready[tu_component]);
    assign coeff_ready = rejected || (coeff_component < 3 && levels_ready[coeff_component]);

    hevc_first_ctu_ac #(.FIRST_ONLY(ROOTS != FRAME_CTUS), .FIRST_ROOTS(ROOTS),
                       .ALLOW_ANGULAR(1), .DESCRIBE_TUS(1),
                       .PRELOAD_RESIDUAL_CONTEXTS(PRELOAD_RESIDUAL_CONTEXTS),
                       .PRELOAD_SYNTAX_CONTEXTS(PRELOAD_SYNTAX_CONTEXTS),
                       .PREPARE_RESIDUAL_GROUP_CONTEXTS(PREPARE_RESIDUAL_GROUP_CONTEXTS)) syntax (
        .clk, .reset, .in_valid(in_valid && !packet_closed), .in_ready(syntax_in_ready), .in_last, .in_data,
        .coeff_valid, .coeff_ready, .coeff_component, .coeff_log2_size(), .coeff_x, .coeff_y,
        .coeff_level, .coeff_tu_done,
        .tu_valid, .tu_ready, .tu_coded, .tu_component, .tu_log2_size, .tu_x, .tu_y, .tu_mode,
        .leaf_valid(), .leaf_split(), .leaf_dc_prediction(), .leaf_luma_mode(), .leaf_chroma_mode(),
        .leaf_ready(1'b1), .ctu_index(), .leaf_index(), .ctu_column(), .ctu_row(), .cu_x(), .cu_y(),
        .slice_qp, .result_valid(syntax_result_valid), .result_supported(syntax_supported),
        .result_ready(1'b1), .malformed(syntax_malformed), .vcl_start, .idr_start, .au_end
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            packet_closed <= 0;
            framing_done <= 0;
            saw_idr <= 0;
            syntax_accepted <= 0;
            packet_error <= 0;
            rejected <= 0;
            reported <= 0;
            result_valid <= 0;
            result_supported <= 0;
            malformed <= 0;
        end else begin
            if (in_valid && in_ready && in_last) packet_closed <= 1;
            if (au_end) framing_done <= 1;
            if (idr_start) saw_idr <= 1;
            if (syntax_result_valid && syntax_supported) syntax_accepted <= 1;
            if (syntax_malformed) packet_error <= 1;
            if (reject_now) rejected <= 1;
            if (result_valid && result_ready) result_valid <= 0;
            if (packet_closed && framing_complete && !reported &&
                ((rejected && stalled == 0) || (!rejected && !reject_now && syntax_accepted && busy == 0))) begin
                reported <= 1;
                result_valid <= 1;
                result_supported <= !rejected;
                malformed <= packet_error || syntax_malformed;
            end
        end
    end

    for (genvar plane=0; plane<3; plane++) begin : planes
        logic recon_tu_valid, recon_tu_ready, recon_tu_coded;
        logic recon_coeff_valid, recon_coeff_ready, recon_coeff_done;
        logic recon_pixel_valid;
        logic [12:0] recon_tu_x, recon_tu_y;
        logic [2:0] recon_tu_log2_size;
        logic [5:0] recon_tu_mode, recon_luma_qp;
        logic [4:0] recon_coeff_x, recon_coeff_y;
        logic signed [15:0] recon_coeff_level;
        logic [PENDING_BITS-1:0] outstanding;
        wire plane_tu_valid = !rejected && tu_valid && tu_component == 2'(plane);
        wire plane_coeff_valid = !rejected && coeff_valid && coeff_component == 2'(plane);
        wire plane_coeff_done = !rejected && coeff_tu_done && coeff_component == 2'(plane);
        wire accept_tu = plane_tu_valid && desc_ready[plane];
        wire finish_tu = pixel_valid[plane] && pixel_ready[plane] && pixel_last[plane];
        // Keep a beat already visible to a stalled sink stable even on rejection.
        wire plane_reset = reset || (rejected && !stalled[plane]);
        wire show_pixel = !rejected || stalled[plane];

        assign busy[plane] = outstanding != 0;
        assign pixel_valid[plane] = show_pixel && recon_pixel_valid;

        always_ff @(posedge clk) begin
            if (reset) stalled[plane] <= 0;
            else stalled[plane] <= pixel_valid[plane] && !pixel_ready[plane];
            if (plane_reset) outstanding <= 0;
            else case ({accept_tu,finish_tu})
                2'b10: outstanding <= outstanding+1'b1;
                2'b01: outstanding <= outstanding-1'b1;
                default: ;
            endcase
        end

        if (QUEUE_DEPTH != 0) begin : queued
            logic queue_ready, out_valid, out_ready;
            logic [43:0] incoming, outgoing;
            wire coeff_push = plane_coeff_valid && queue_ready;
            assign desc_ready[plane] = queue_ready;
            assign levels_ready[plane] = queue_ready;
            assign incoming = plane_coeff_done ? {2'd2,42'd0} :
                              coeff_push ? {2'd1,16'd0,coeff_x,coeff_y,coeff_level} :
                              {2'd0,tu_coded,tu_x,tu_y,tu_log2_size,tu_mode,slice_qp};
            assign recon_tu_valid = out_valid && outgoing[43:42] == 0;
            assign recon_coeff_valid = out_valid && outgoing[43:42] == 1;
            assign recon_coeff_done = out_valid && outgoing[43:42] == 2;
            assign out_ready = (recon_tu_valid && recon_tu_ready) ||
                               (recon_coeff_valid && recon_coeff_ready) || recon_coeff_done;
            assign {recon_tu_coded,recon_tu_x,recon_tu_y,recon_tu_log2_size,recon_tu_mode,recon_luma_qp} =
                outgoing[41:0];
            assign {recon_coeff_x,recon_coeff_y,recon_coeff_level} = outgoing[25:0];
            hevc_natural_tu_fifo #(.DEPTH(QUEUE_DEPTH)) queue (
                .clk, .reset(plane_reset), .push(accept_tu || coeff_push || plane_coeff_done),
                .push_data(incoming), .room_for_token(queue_ready), .next_valid(out_valid),
                .next_ready(out_ready), .next_data(outgoing)
            );
        end else begin : direct
            assign desc_ready[plane] = recon_tu_ready;
            assign levels_ready[plane] = recon_coeff_ready;
            assign {recon_tu_valid,recon_tu_coded,recon_tu_x,recon_tu_y,recon_tu_log2_size,recon_tu_mode,recon_luma_qp} =
                {plane_tu_valid,tu_coded,tu_x,tu_y,tu_log2_size,tu_mode,slice_qp};
            assign {recon_coeff_valid,recon_coeff_done,recon_coeff_x,recon_coeff_y,recon_coeff_level} =
                {plane_coeff_valid,plane_coeff_done,coeff_x,coeff_y,coeff_level};
        end

        hevc_natural_reconstruct_plane #(.CHROMA(plane != 0)) reconstruction (
            .clk, .reset(plane_reset), .tu_valid(recon_tu_valid), .tu_ready(recon_tu_ready),
            .tu_coded(recon_tu_coded), .tu_x(recon_tu_x), .tu_y(recon_tu_y),
            .tu_log2_size(recon_tu_log2_size), .tu_mode(recon_tu_mode), .luma_qp(recon_luma_qp),
            .strong_smoothing(1'b1), .coeff_valid(recon_coeff_valid), .coeff_done(recon_coeff_done),
            .coeff_ready(recon_coeff_ready), .coeff_x(recon_coeff_x), .coeff_y(recon_coeff_y),
            .coeff_level(recon_coeff_level), .pixel_valid(recon_pixel_valid),
            .pixel_ready(show_pixel && pixel_ready[plane]), .pixel_x(pixel_x[plane]),
            .pixel_y(pixel_y[plane]), .pixel(pixel[plane]), .pixel_last(pixel_last[plane])
        );
    end
endmodule
