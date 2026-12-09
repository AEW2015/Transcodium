`timescale 1ns/1ps

// The queued transport carries Annex B bytes through its existing byte FIFO.
// The viewport source lives on-chip for the duration of the access unit.
module prores_avc_pcm_dma (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_RESET reset" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    input logic byte_ready,
    output logic byte_valid, byte_last, keyframe, stream_error,
    output logic [7:0] byte_data
);
    logic encoder_ready, frame_valid, frame_good;

    assign in_ready = encoder_ready && !stream_error;
    assign keyframe = 1;
    prores_avc_pcm_viewport encoder (
        .clk, .reset, .in_valid(in_valid && !stream_error), .in_last, .in_data, .in_ready(encoder_ready),
        .byte_ready, .byte_valid, .byte_last, .byte_data, .frame_valid, .frame_good, .frame_ready(1'b1)
    );

    always_ff @(posedge clk) begin
        if (reset) stream_error <= 0;
        else if (frame_valid && !frame_good) stream_error <= 1;
    end
endmodule
