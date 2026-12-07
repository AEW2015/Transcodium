`timescale 1ns/1ps

module prores_stripe_profile (
    input logic clk, reset,
    input logic in_valid, in_ready, pair_ready,
    input logic payload_valid, payload_ready,
    input logic slice_valid, schedule_ready,
    input logic transforming, out_valid, out_ready,
    input logic status_valid, status_ready,
    input logic [3:0] status
);
    int bytes, input_wait, payload_wait, scheduler_wait, transform_busy, sample_beats, sample_wait;
    int frame_index;

    always @(posedge clk) begin
        if (reset || (status_valid && status_ready)) begin
            if (!reset && status == 0) begin
                $display("PRORES_STRIPE_PROFILE frame=%0d bytes=%0d input_wait=%0d payload_wait=%0d scheduler_wait=%0d transform_busy=%0d sample_beats=%0d sample_wait=%0d",
                         frame_index, bytes, input_wait, payload_wait, scheduler_wait,
                         transform_busy, sample_beats, sample_wait);
                frame_index <= frame_index + 1;
            end
            if (reset) frame_index <= 0;
            bytes <= 0;
            input_wait <= 0;
            payload_wait <= 0;
            scheduler_wait <= 0;
            transform_busy <= 0;
            sample_beats <= 0;
            sample_wait <= 0;
        end else begin
            if (in_valid && in_ready) bytes <= bytes + (pair_ready ? 2 : 1);
            if (in_valid && !in_ready) input_wait <= input_wait + 1;
            if (payload_valid && !payload_ready) payload_wait <= payload_wait + 1;
            if (slice_valid && !schedule_ready) scheduler_wait <= scheduler_wait + 1;
            if (transforming) transform_busy <= transform_busy + 1;
            if (out_valid && out_ready) sample_beats <= sample_beats + 1;
            if (out_valid && !out_ready) sample_wait <= sample_wait + 1;
        end
    end
endmodule

bind prores_packet_decode_split prores_stripe_profile profile (
    .clk, .reset, .in_valid, .in_ready, .pair_ready, .payload_valid, .payload_ready,
    .slice_valid, .schedule_ready, .transforming(transform_state != IDLE), .out_valid, .out_ready,
    .status_valid, .status_ready, .status
);
