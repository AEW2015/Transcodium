`timescale 1ns/1ps
// Only the synthetic RAW12 source is selected. The two clocks run in
// lockstep for this functional test, with no PHY, JTAG or CDC timing model.
module cam_vio(
    input wire clk, input wire [15:0] probe_in0, output wire [8:0] probe_out0
);
    // Start the pattern at the first tick after 16 reset clocks.
    logic [4:0] count = 0;
    always @(posedge clk) if (!count[4]) count <= count + 1'b1;
    assign probe_out0 = {count[4], 8'd0};
endmodule

module xpm_cdc_single #(
    parameter int DEST_SYNC_FF = 3, SRC_INPUT_REG = 1
) (
    input wire src_clk, src_in, dest_clk, output wire dest_out
);
    assign dest_out = src_in;
endmodule

module xpm_cdc_array_single #(
    parameter int DEST_SYNC_FF = 2, SRC_INPUT_REG = 0, WIDTH = 12
) (
    input wire src_clk, dest_clk,
    input wire [WIDTH-1:0] src_in, output wire [WIDTH-1:0] dest_out
);
    assign dest_out = src_in;
endmodule

module imx477_csi(
    input wire dphy_clk_200M, video_aclk, video_aresetn, ctrl_core_en,
    input wire [1:0] active_lanes,
    input wire mipi_phy_if_clk_p, mipi_phy_if_clk_n,
    input wire [1:0] mipi_phy_if_data_p, mipi_phy_if_data_n,
    output wire [23:0] video_out_tdata,
    output wire video_out_tuser, video_out_tlast, video_out_tvalid,
    input wire video_out_tready
);
    assign video_out_tdata = 0;
    assign {video_out_tuser, video_out_tlast, video_out_tvalid} = 0;
endmodule

// Probe the accepted ISP words in simulation without adding a hardware tap.
module pattern_top(
    input wire clk, reset, byte_ready,
    output wire byte_valid, byte_first, byte_last, byte_abort, error,
    output wire [7:0] byte_data,
    output wire [63:0] source_frame_id, source_capture_ticks,
    output wire write_pixel,
    output wire [1:0] plane,
    output wire [10:0] x, y,
    output wire [31:0] data
);
    wire camera_sda, camera_scl, camera_sda2, camera_scl2;
    imx477_av1_stream dut (
        .clk, .reset, .ref200(clk), .mipi_clk_p(1'b0), .mipi_clk_n(1'b0),
        .mipi_data_p(2'd0), .mipi_data_n(2'd0),
        .camera_power(), .camera_aux(), .camera_power2(), .camera_aux2(),
        .camera_sda, .camera_scl, .camera_sda2, .camera_scl2,
        .source_frame_id, .source_capture_ticks, .error,
        .byte_valid, .byte_first, .byte_last, .byte_abort, .byte_data, .byte_ready
    );
    assign write_pixel = dut.pixel_valid && dut.pixel_ready;
    assign {plane, x, y, data} = {dut.pixel_plane, dut.pixel_x, dut.pixel_y, dut.pixel_data};
endmodule
