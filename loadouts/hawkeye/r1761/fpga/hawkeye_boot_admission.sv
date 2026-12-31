// Trial 111 diagnostic. Preserve the original single-use interlock.
// Only a PCIe BAR write can consume the session. Reads, enumeration and
// pre-use hot resets cannot consume it. No operation rearms it.
module hawkeye_boot_admission (
    input logic core_clk, control_clk, memory_clk,
    input logic core_reset_n, control_reset_n,
    input logic memory_reset_n, memory_ready, memory_fault,
    input logic link_up, config_valid, bus_master, bar_up, failed,
    input logic [5:0] owned,
    // Existing one-cycle staged BAR window. Physical 0x9f8 maps to 0x8f8.
    input logic [11:0] offset,
    input logic write_valid,
    input logic [31:0] write_data,
    output logic [31:0] arm_read,
    output logic core_admit, control_admit, memory_admit,
    output logic control_quarantined, core_quarantined
);
    logic consumed = 0, active = 0;
    wire control_ready;
    p4_bank_a_peer ready_sync (.clk(core_clk), .peer_live(control_reset_n),
                               .ready(control_ready));
    wire eligible = core_reset_n && bar_up && link_up && config_valid &&
                    !bus_master && control_ready && !failed && !(|owned) && !consumed;
    wire selected = offset == 12'h8f8;
    wire accept = selected && write_valid && write_data == 32'h41524d31 && eligible;
    // consumed survives PCIe reset. Even reset during activation burns the
    // attempt. active is cleared asynchronously if the PCIe clock stops.
    always_ff @(posedge core_clk)
        if (accept) consumed <= 1;
    always_ff @(posedge core_clk or negedge core_reset_n)
        if (!core_reset_n) active <= 0;
        else if (accept) active <= 1;

    // The endpoint's internal synchronizer delays start, but its live
    // register also has a direct asynchronous clear. Assert on loss even if
    // the control clock stops. Deassert only on the control clock.
    wire control_healthy = control_reset_n && active;
    (* preserve, dont_retime, altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] control_release = '0;
    always_ff @(posedge control_clk or negedge control_healthy)
        if (!control_healthy) control_release <= '0;
        else control_release <= {control_release[0], 1'b1};

    // Memory health remains independent of the PCIe reset and arm bit.
    p4_bank_a_interlock interlock (
        .core_clk, .control_clk, .memory_clk,
        .core_reset_n(core_reset_n && active),
        .control_reset_n(control_release[1]),
        .memory_reset_n, .memory_ready, .memory_fault,
        .core_admit, .control_admit, .memory_admit,
        .control_quarantined, .core_quarantined
    );
    assign arm_read = selected ? {28'h41524d0, failed || core_quarantined,
                                  core_admit, consumed, eligible} : 32'b0;
endmodule
