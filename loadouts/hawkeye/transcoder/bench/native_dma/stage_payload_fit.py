#!/usr/bin/env python3
"""Stage native payload DMA onto an existing flat HawkEye mailbox project."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
SHELL = HERE.parent.parent / "shell"
sys.path.insert(0, str(SHELL))
from prepare_native_mailbox import replace_once


NATIVE_PORTS = """    output wire core_link, core_bus_master, core_config_valid,
    output wire [15:0] core_requester,
    output wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error,
    output wire [255:0] core_rx_tlp,
    output wire hip_tx_ready,
    input wire hip_tx_valid, hip_tx_sop, hip_tx_eop,
    input wire [1:0] hip_tx_empty,
    input wire [255:0] hip_tx_tlp,
    output wire legacy_valid, legacy_sop, legacy_eop,
    output wire [1:0] legacy_empty,
    output wire [255:0] legacy_tlp,
    input wire legacy_issue, bulk_busy
"""
PORT_NAMES = """
core_link core_bus_master core_config_valid core_requester
core_rx_valid core_rx_sop core_rx_eop core_rx_error core_rx_tlp
hip_tx_ready hip_tx_valid hip_tx_sop hip_tx_eop hip_tx_empty hip_tx_tlp
legacy_valid legacy_sop legacy_eop legacy_empty legacy_tlp legacy_issue bulk_busy
""".split()


def change(path, edits):
    source = path.read_text()
    for old, new in edits:
        source = replace_once(source, old, new)
    path.write_text(source)


def native(output):
    wrapper = output / "hawkeye_pcie_native_mailbox.sv"
    change(wrapper, [
        ("    input  wire [31:0] bar_readdata\n", "    input  wire [31:0] bar_readdata,\n" + NATIVE_PORTS),
        ("    hawkeye_native_dma_mailbox application (", """    assign core_link = link_up_sync;
    assign core_bus_master = bus_master;
    assign core_config_valid = config_valid;
    assign core_requester = requester_id;
    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, rx_sop, rx_eop, rx_error, rx_data};
    assign hip_tx_ready = tx_ready;
    assign {tx_valid, tx_sop, tx_eop, tx_empty, tx_data} =
           {hip_tx_valid, hip_tx_sop, hip_tx_eop, hip_tx_empty, hip_tx_tlp};
    hawkeye_native_dma_mailbox application ("""),
        (".rx_bar(rx_bar), .rx_data(rx_data), .tx_ready(tx_ready), .tx_valid(tx_valid),\n"
         "        .tx_data(tx_data), .tx_empty(tx_empty), .tx_sop(tx_sop), .tx_eop(tx_eop),",
         ".rx_bar(rx_bar), .rx_data(rx_data), .tx_ready(legacy_issue), .tx_valid(legacy_valid),\n"
         "        .tx_data(legacy_tlp), .tx_empty(legacy_empty), .tx_sop(legacy_sop), .tx_eop(legacy_eop),\n"
         "        .block_legacy_dma(bulk_busy),"),
    ])
    app = output / "hawkeye_native_dma_mailbox.sv"
    change(app, [
        ("    output wire          legacy_dma_idle\n",
         "    output wire          legacy_dma_idle,\n    input wire block_legacy_dma\n"),
        ("    logic ready_delayed;\n", ""),
        ("    assign mailbox_write = bar_write && offset[11] && !reset && link_up && config_valid;",
         """    wire bulk_bar = offset >= 12'h400 && offset < 12'h500;
    wire legacy_bar_write = bar_write && !block_legacy_dma;
    assign mailbox_write = bar_write && (offset[11] || bulk_bar) && !reset && link_up && config_valid;"""),
        ("    wire tx_allowed = !reset && link_up && config_valid && ready_delayed;",
         "    wire tx_allowed = !reset && link_up && config_valid;"),
        ("""    wire completion_issue = tx_allowed && completion_pending && !(sg_pending && !sg_sop);
    wire sg_issue = tx_allowed && sg_pending && !completion_issue;
    wire smoke_issue = tx_allowed && dma_packet && !completion_issue && !sg_issue;
    wire tx_issue = completion_issue || sg_issue || smoke_issue;""",
         """    wire completion_offer = tx_allowed && completion_pending && !(sg_pending && !sg_sop);
    wire sg_offer = tx_allowed && sg_pending && !completion_offer;
    wire smoke_offer = tx_allowed && dma_packet && !completion_offer && !sg_offer;
    wire completion_issue = tx_ready && completion_offer;
    wire sg_issue = tx_ready && sg_offer;
    wire smoke_issue = tx_ready && smoke_offer;
    assign tx_valid = completion_offer || sg_offer || smoke_offer;
    assign tx_data = next_tx_data;
    assign tx_empty = next_tx_empty;
    assign tx_sop = !sg_offer || sg_sop;
    assign tx_eop = !sg_offer || sg_eop;"""),
        (".requester_id(requester_id), .bar_write(bar_write),",
         ".requester_id(requester_id), .bar_write(legacy_bar_write),"),
        ("default: return address[11] ? mailbox_readdata : 32'd0;",
         "default: return address[11] || (address >= 12'h400 && address < 12'h500) ? mailbox_readdata : 32'd0;"),
        ("if (sg_issue) begin\n            next_tx_data", "if (sg_offer) begin\n            next_tx_data"),
        ("else if (completion_issue) begin\n            next_tx_data",
         "else if (completion_offer) begin\n            next_tx_data"),
        ("""        tx_valid <= tx_issue;
        if (tx_issue) begin
            tx_data <= next_tx_data;
            tx_empty <= next_tx_empty;
            tx_sop <= !sg_issue || sg_sop;
            tx_eop <= !sg_issue || sg_eop;
        end
""", ""),
        ("            ready_delayed <= 0;\n", ""),
        ("""            // Arria 10 Avalon-ST TX readyLatency is two cycles in this wrapper.
            ready_delayed <= tx_ready;
""", ""),
        ("if (bar_write && !busy && !sg_busy", "if (legacy_bar_write && !busy && !sg_busy"),
    ])


def static_mailbox(output):
    path = output / "hawkeye_control_mailbox.sv"
    shutil.copy2(SHELL / path.name, path)
    change(path, [
        ("    input logic [1:0] input_available,",
         """    input logic [1:0] input_available,
    input logic [1:0] bulk_block,
    output logic [1:0] bulk_lease_valid,
    output logic [1:0][31:0] bulk_lease_length,"""),
        ("    wire memory_allowed = !isolated && ACTIVE_STREAMS[bank]",
         """    assign bulk_lease_valid = lease_valid;
    assign bulk_lease_length = output_length;
    wire memory_allowed = !bulk_block[bank] && !isolated && ACTIVE_STREAMS[bank]"""),
        ("8'h60, 8'h61: if (request_write && command_ready[selected_stream]",
         "8'h60, 8'h61: if (request_write && !bulk_block[selected_stream] && command_ready[selected_stream]"),
        ("8'h64, 8'h65: if (request_write && lease_valid[selected_stream]",
         "8'h64, 8'h65: if (request_write && !bulk_block[selected_stream] && lease_valid[selected_stream]"),
        ("8'h66, 8'h67: if (request_write && stream_reset_ready[selected_stream]",
         "8'h66, 8'h67: if (request_write && !bulk_block[selected_stream] && stream_reset_ready[selected_stream]"),
        ("8'h1a: if (request_write && !swap_valid", "8'h1a: if (request_write && !(|bulk_block) && !swap_valid"),
    ])


def integration(output, top):
    paths = [top]
    jtag = output / "codec_fit_jtag_mailbox.svh"
    if jtag.exists():
        paths.append(jtag)
    for path in paths:
        change(path, [(".bar_address, .bar_write, .bar_writedata, .bar_readdata,",
                       ".bar_address, .bar_write, .bar_writedata, .bar_readdata(pio_bar_readdata),")])
    edits = [
        ("    wire [31:0] bar_writedata, bar_readdata;",
         "    wire [31:0] bar_writedata, bar_readdata, pio_bar_readdata;\n"
         '    `include "hawkeye_payload_fit.svh"'),
        ("    assign dma_idle = host_idle && pcie_idle_sync[1];",
         "    assign dma_idle = host_idle && pcie_idle_sync[1] && !(|bulk_block);"),
        ("        .bar_readdata(bar_readdata)\n", "        .bar_readdata(bar_readdata),\n" +
         ",\n".join(f"        .{name}({name})" for name in PORT_NAMES) + "\n"),
    ]
    for index, bank in enumerate(("a", "b")):
        edits += [
            (f"        .bridge_idle({bank}_idle),\n        .persona_request(persona_request_{bank})",
             f"        .bridge_idle(base_bridge_idle[{index}]),\n        .persona_request(persona_request_{bank})"),
            (f"        .bridge_request(bridge_request_{bank}),\n        .bridge_response(bridge_response_{bank}),",
             f"        .bridge_request(base_request[{index}]),\n        .bridge_response(base_response[{index}]),"),
        ]
    change(top, edits)


def stage(base, output):
    if base.parent != output.parent:
        raise ValueError("use a sibling output to preserve generated relative source paths")
    preparation = json.loads((base / "preparation.json").read_text())
    if preparation["stream_count"] != 1 or preparation["physical_pr_controller"] or len(preparation["revisions"]) != 1:
        raise ValueError("start from a flat single-stream --host-mailbox fit")
    output.mkdir()
    for item in base.iterdir():
        if item.is_file() and item.suffix in {".sv", ".svh", ".sdc", ".qpf", ".qsf"}:
            shutil.copy2(item, output / item.name)
    shutil.copytree(base / "prepared", output / "prepared")
    project = preparation["revisions"][0]
    top = output / f"{project}.sv"
    qsf = output / f"{project}.qsf"
    native(output)
    static_mailbox(output)
    integration(output, top)
    shutil.copy2(HERE / "hawkeye_payload_fit.svh", output / "hawkeye_payload_fit.svh")
    snapshot = output / "prepared" / "native_dma"
    snapshot.mkdir()
    sources = []
    for path in sorted(HERE.glob("*.sv")):
        if not path.name.endswith("_tb.sv"):
            frozen = snapshot / path.name
            shutil.copy2(path, frozen)
            sources.append(frozen)
    text = qsf.read_text()
    original = os.path.relpath(SHELL / "hawkeye_control_mailbox.sv", output)
    text = replace_once(text, f'SYSTEMVERILOG_FILE "{original}"',
                        'SYSTEMVERILOG_FILE "hawkeye_control_mailbox.sv"')
    for source in sources:
        text += f'set_global_assignment -name SYSTEMVERILOG_FILE "{os.path.relpath(source, output)}"\n'
    qsf.write_text(text)
    timing = output / "codec_fit.sdc"
    with timing.open("a") as stream:
        stream.write("\n" + (HERE / "hawkeye_payload_cdc.sdc").read_text())
    payload_sources = [*sources, top, output / "hawkeye_payload_fit.svh", output / "hawkeye_control_mailbox.sv",
                       output / "hawkeye_native_dma_mailbox.sv", output / "hawkeye_pcie_native_mailbox.sv"]
    jtag = output / "codec_fit_jtag_mailbox.svh"
    if jtag.is_file():
        payload_sources.append(jtag)
    hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (*payload_sources, qsf, timing)}
    preparation["sources"].pop(original, None)
    preparation["sources"].update({os.path.relpath(path, output): hashes[path] for path in payload_sources})
    preparation["project_files"].update({path.name: hashes[path] for path in (qsf, timing)})
    receipt = {"base": str(base), "stage": str(output), "scope": "flat single-stream bulk transport candidate",
               "files": {str(path): digest for path, digest in hashes.items()}}
    preparation["payload_dma"] = receipt
    (output / "preparation.json").write_text(json.dumps(preparation, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.base.resolve(strict=True), args.output.resolve())


if __name__ == "__main__":
    main()
