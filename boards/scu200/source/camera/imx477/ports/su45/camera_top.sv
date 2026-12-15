`timescale 1ns/1ps

// XCSU45P-SBVD529. The receiver samples on rising byte_clk whenever
// byte_valid is high. A terminal byte_abort cancels the entire open tile.
module su45_camera_top #(
    parameter bit CODEC_225 = 0
) (
    input  wire sys_diff_clock_clk_p, sys_diff_clock_clk_n, resetn,
    input  wire mipi_clk_p, mipi_clk_n,
    input  wire [1:0] mipi_data_p, mipi_data_n,
    output wire camera_power, camera_aux, camera_power2, camera_aux2,
    inout  wire camera_sda, camera_scl, camera_sda2, camera_scl2,
    output wire byte_clk,
    output wire [7:0] byte_data,
    output wire byte_valid, byte_first, byte_last, byte_key, byte_abort, error
);
    wire ref_in, ref200, feedback, locked, codec_unbuffered, clk, reset;
    IBUFDS reference_input (.I(sys_diff_clock_clk_p), .IB(sys_diff_clock_clk_n), .O(ref_in));
    BUFG reference_buffer (.I(ref_in), .O(ref200));

    // The D-PHY and camera VIO always use 200 MHz. Integer MMCM ratios
    // produce 1500/8 = 187.5 MHz or 1350/6 = 225 MHz for the video path.
    MMCME4_BASE #(
        .CLKIN1_PERIOD(5.000),
        .DIVCLK_DIVIDE(CODEC_225 ? 4 : 2),
        .CLKFBOUT_MULT_F(CODEC_225 ? 27.0 : 15.0),
        .CLKOUT0_DIVIDE_F(CODEC_225 ? 6.0 : 8.0)
    ) mmcm (
        .CLKIN1(ref200), .CLKFBIN(feedback), .CLKFBOUT(feedback),
        .PWRDWN(1'b0), .RST(!resetn), .LOCKED(locked), .CLKOUT0(codec_unbuffered)
    );
    BUFG codec_buffer (.I(codec_unbuffered), .O(clk));
    xpm_cdc_sync_rst #(.DEST_SYNC_FF(5), .INIT(1), .INIT_SYNC_FF(1))
        reset_sync (.src_rst(!resetn || !locked), .dest_clk(clk), .dest_rst(reset));

    wire valid, first, last, key, abort_tile, fault;
    wire [7:0] data;
    imx477_av1_stream stream (
        .clk, .reset, .ref200, .mipi_clk_p, .mipi_clk_n, .mipi_data_p, .mipi_data_n,
        .camera_power, .camera_aux, .camera_power2, .camera_aux2,
        .camera_sda, .camera_scl, .camera_sda2, .camera_scl2,
        .source_frame_id(), .source_capture_ticks(),
        .byte_ready(1'b1), .byte_data(data), .byte_valid(valid), .byte_first(first),
        .byte_last(last), .byte_key(key), .byte_abort(abort_tile), .error(fault)
    );

    // Launch a single data beat on the rising edge of the internal clock.
    // Keep the second stage at the pad, near the forwarded clock output.
    logic [13:0] beat = '0;
    (* IOB = "TRUE" *) logic [13:0] pins = '0;
    always_ff @(posedge clk) begin
        beat <= reset ? '0 : {fault, abort_tile, key, last, first, valid, data};
        pins <= beat;
    end
    assign {error, byte_abort, byte_key, byte_last, byte_first, byte_valid, byte_data} = pins;
    // Data changes on falling byte_clk. The receiver gets half a period
    // for setup and half a period for hold at the nominal sampling point.
    ODDRE1 #(.SIM_DEVICE("SPARTAN_ULTRASCALE_PLUS")) forward_clk (
        .C(clk), .D1(1'b0), .D2(1'b1), .SR(1'b0), .Q(byte_clk)
    );
endmodule
