`timescale 1ns/1ps

module imx477_av1_frontend #(
    parameter bit FRAME_METADATA = 0
) (
    input logic clk, reset,
    input logic ref200, mipi_clk_p, mipi_clk_n,
    input logic [1:0] mipi_data_p, mipi_data_n,
    output wire camera_power, camera_aux, camera_power2, camera_aux2,
    inout wire camera_sda, camera_scl, camera_sda2, camera_scl2,
    input logic request_valid, request_last,
    output wire pattern,
    output logic request_ready,
    input logic capture_open,
    output logic pixel_valid, source_valid, source_good, error,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic [63:0] source_frame_id, source_capture_ticks,
    input logic pixel_ready, source_ready
);
    wire [8:0] control;
    (* ASYNC_REG = "TRUE" *) logic [1:0] camera_power_sync = 0;
    // PCIe queue recovery resets the capture transaction. Keep the powered
    // CSI receiver and ISP running so the next transaction can find a SOF.
    wire test_pattern;
    assign pattern = test_pattern;
    xpm_cdc_single #(.DEST_SYNC_FF(3), .SRC_INPUT_REG(1)) pattern_cdc (
        .src_clk(ref200), .src_in(control[8]), .dest_clk(clk), .dest_out(test_pattern)
    );
    wire video_reset = !(camera_power_sync[1] || test_pattern);
    wire word_valid, word_sof, word_eol, input_loss, config_failed;
    wire [31:0] word_data;
    wire [63:0] word_frame_id, word_capture_ticks;
    wire word_metadata_valid;
    wire input_valid, input_sof, input_eol, input_ready, input_fault;
    wire [31:0] input_data;
    wire request_error;
    wire [7:0] video_status;
    wire [11:0] debug_readback;
    logic [11:0] debug_seen = 0;

    cam_vio camera_debug(.clk(ref200),
                         .probe_in0({debug_readback,camera_sda2,camera_scl2,camera_sda,camera_scl}),
                         .probe_out0(control));
    assign camera_power = control[0];
    assign {camera_aux2,camera_aux,camera_power2} = control[3:1];
    assign camera_scl = control[4] ? 1'b0 : 1'bz;
    assign camera_sda = control[5] ? 1'b0 : 1'bz;
    assign camera_scl2 = control[6] ? 1'b0 : 1'bz;
    assign camera_sda2 = control[7] ? 1'b0 : 1'bz;

    always_ff @(posedge clk) camera_power_sync <= {camera_power_sync[0],camera_power};
    always_ff @(posedge clk) begin
        if (video_reset) debug_seen <= 0;
        else debug_seen <= debug_seen | {request_error, source_valid, capture_open,
                                        request_valid && request_ready && request_last, video_status};
    end
    xpm_cdc_array_single #(.DEST_SYNC_FF(2), .SRC_INPUT_REG(0), .WIDTH(12)) debug_cdc (
        .src_clk(clk), .src_in(debug_seen), .dest_clk(ref200), .dest_out(debug_readback)
    );

    imx477_video video (.test_pattern, .sensor_on(camera_power_sync[1]),
        .ref200, .mipi_clk_p, .mipi_clk_n, .mipi_data_p, .mipi_data_n, .clk, .reset(video_reset),
        .white_balance(24'hb34043), .word_valid, .word_sof, .word_eol, .word_data, .input_loss,
        .config_failed, .video_status, .word_frame_id, .word_capture_ticks, .word_metadata_valid
    );
    imx477_av1_request #(.TIMEOUT_CYCLES(125000000)) requests (
        .clk, .reset, .capture_open, .request_valid, .request_last, .request_ready,
        .word_valid, .word_sof, .word_eol, .word_data,
        .camera_fault(input_loss || config_failed || (FRAME_METADATA && word_sof && !word_metadata_valid)),
        .word_frame_id, .word_capture_ticks, .source_frame_id, .source_capture_ticks,
        .in_valid(input_valid), .in_sof(input_sof), .in_eol(input_eol), .in_fault(input_fault),
        .in_data(input_data), .in_ready(input_ready), .source_retired(source_valid && source_ready),
        .request_error
    );
    imx477_av1_source source (
        .clk, .reset, .capture_open,
        .in_valid(input_valid), .in_sof(input_sof), .in_eol(input_eol), .in_fault(input_fault),
        .in_data(input_data), .in_ready(input_ready), .pixel_valid, .pixel_ready,
        .pixel_plane, .pixel_x, .pixel_y, .pixel_data, .source_valid, .source_good, .source_ready
    );

    assign error = request_error || (source_valid && !source_good);
endmodule
