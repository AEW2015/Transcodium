"""Stage a BAR0-extension native PCIe wrapper without altering the starter."""

from pathlib import Path


STARTER = Path(__file__).resolve().parents[2]


def replace_once(source, original, replacement):
    if source.count(original) != 1:
        raise ValueError(f"native starter wrapper differs at {original!r}")
    return source.replace(original, replacement, 1)


def prepare_mailbox_native(project, output):
    wrapper = (project / "hawkeye_pcie_native.sv").read_text(encoding="utf-8")
    wrapper = replace_once(wrapper, "module hawkeye_pcie_native (", "module hawkeye_pcie_native_mailbox (")
    wrapper = replace_once(wrapper, "    output wire [7:0] pcie_tx\n", """    output wire [7:0] pcie_tx,
    output wire pcie_mailbox_clk, pcie_mailbox_reset_n, pcie_legacy_dma_idle,
    output wire [11:0] bar_address,
    output wire bar_write,
    output wire [31:0] bar_writedata,
    input  wire [31:0] bar_readdata
""")
    wrapper = replace_once(wrapper, "    native_dma application (", """    assign pcie_mailbox_clk = core_clk;
    assign pcie_mailbox_reset_n = !reset && link_up_sync;

    hawkeye_native_dma_mailbox application (""")
    wrapper = replace_once(wrapper, "        .tx_data(tx_data), .tx_empty(tx_empty), .tx_sop(tx_sop), .tx_eop(tx_eop)\n",
        """        .tx_data(tx_data), .tx_empty(tx_empty), .tx_sop(tx_sop), .tx_eop(tx_eop),
        .mailbox_address(bar_address), .mailbox_write(bar_write),
        .mailbox_writedata(bar_writedata), .mailbox_readdata(bar_readdata),
        .legacy_dma_idle(pcie_legacy_dma_idle)
""")

    application = (STARTER / "pcie_native" / "native_dma.sv").read_text(encoding="utf-8")
    application = replace_once(application, "module native_dma (", "module hawkeye_native_dma_mailbox (")
    application = replace_once(application, "    output logic        tx_sop, tx_eop\n", """    output logic        tx_sop, tx_eop,
    output wire [11:0]   mailbox_address,
    output wire          mailbox_write,
    output wire [31:0]   mailbox_writedata,
    input  wire [31:0]   mailbox_readdata,
    output wire          legacy_dma_idle
""")
    anchor = "    wire dma_packet = (state == WRITE_HOST || state == READ_HOST) && bus_master;"
    application = replace_once(application, anchor, """    assign mailbox_address = offset;
    assign mailbox_write = bar_write && offset[11] && !reset && link_up && config_valid;
    assign mailbox_writedata = payload;
""" + anchor)
    application = replace_once(application, "    wire [31:0] sg_status, sg_completed;",
                               "    wire [31:0] sg_status, sg_completed;\n    assign legacy_dma_idle = !busy && !sg_busy;")
    application = replace_once(application, "            default: return 32'b0;", """            default: return address[11] ? mailbox_readdata : 32'd0;""")
    wrapper_path = output / "hawkeye_pcie_native_mailbox.sv"
    app_path = output / "hawkeye_native_dma_mailbox.sv"
    wrapper_path.write_text(wrapper, encoding="utf-8")
    app_path.write_text(application, encoding="utf-8")
    return wrapper_path, app_path
