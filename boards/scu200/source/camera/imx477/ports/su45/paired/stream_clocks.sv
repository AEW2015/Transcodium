`timescale 1ns/1ps
module stream_clocks(input wire ref200, resetn, pcie_clk,
                   output wire codec_clk, reset_codec, reset_pcie);
    wire clk0_unbuf, feedback, locked;
    MMCME4_BASE #(.CLKIN1_PERIOD(5.000), .DIVCLK_DIVIDE(2),
        .CLKFBOUT_MULT_F(15.0), .CLKOUT0_DIVIDE_F(8.0)) mmcm (
        .CLKIN1(ref200), .CLKFBIN(feedback), .CLKFBOUT(feedback),
        .PWRDWN(1'b0), .RST(!resetn), .LOCKED(locked),
        .CLKOUT0(clk0_unbuf));
    BUFG codec_buffer(.I(clk0_unbuf),.O(codec_clk));
    // Assert only on the local clock edge. All consumers use synchronous resets.
    wire unstable = !resetn || !locked;
    xpm_cdc_sync_rst #(.DEST_SYNC_FF(5), .INIT(1), .INIT_SYNC_FF(1))
        reset_a (.src_rst(unstable),.dest_clk(codec_clk),.dest_rst(reset_codec));
    xpm_cdc_sync_rst #(.DEST_SYNC_FF(5), .INIT(1), .INIT_SYNC_FF(1))
        reset_b (.src_rst(unstable),.dest_clk(pcie_clk),.dest_rst(reset_pcie));
endmodule
