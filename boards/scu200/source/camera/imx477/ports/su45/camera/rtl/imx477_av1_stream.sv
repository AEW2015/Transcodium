`timescale 1ns/1ps
// SCU200 Rev B camera IP plus the memory-free stream interface.
// Supply a 187.5 MHz codec clock and a 200 MHz camera reference.
module imx477_av1_stream (
    input wire clk, reset, ref200,
    input wire mipi_clk_p, mipi_clk_n,
    input wire [1:0] mipi_data_p, mipi_data_n,
    output wire camera_power, camera_aux, camera_power2, camera_aux2,
    inout wire camera_sda, camera_scl, camera_sda2, camera_scl2,
    output wire [63:0] source_frame_id, source_capture_ticks,
    output wire byte_key, error, byte_valid, byte_first, byte_last, byte_abort,
    output wire [7:0] byte_data,
    input wire byte_ready
);
    wire pixel_valid, pixel_ready, source_valid, source_ready, source_good, camera_error;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;
    wire [31:0] pixel_data;
    imx477_stream_camera camera (
        .clk, .reset, .ref200, .mipi_clk_p, .mipi_clk_n, .mipi_data_p, .mipi_data_n,
        .camera_power, .camera_aux, .camera_power2, .camera_aux2,
        .camera_sda, .camera_scl, .camera_sda2, .camera_scl2,
        .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixel_data,
        .source_valid, .source_good, .source_ready, .source_frame_id,
        .source_capture_ticks, .error(camera_error)
    );
    su65_av1_stream encoder (
        .clk, .reset, .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y,
        .pixel_data, .source_valid, .source_good, .source_ready, .byte_data, .byte_valid,
        .byte_key, .byte_ready, .byte_first, .byte_last, .byte_abort
    );
    assign error = camera_error || (byte_valid && byte_abort);
endmodule
