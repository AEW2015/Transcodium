`timescale 1ns/1ps

// Keep PCIe configuration and BAR access live while LPDDR calibrates.
module lpddr_calibration_gate (
    input logic pcie_clk, pcie_reset,
    input logic cal_done_async, host_bme,
    output logic command_enable
);
    (* ASYNC_REG = "TRUE" *) logic [1:0] cal_sync;

    always_ff @(posedge pcie_clk) begin
        if (pcie_reset) cal_sync <= 0;
        else cal_sync <= {cal_sync[0],cal_done_async};
    end

    assign command_enable = host_bme && cal_sync[1];
endmodule
