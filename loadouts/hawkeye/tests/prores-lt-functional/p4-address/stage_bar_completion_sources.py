#!/usr/bin/env python3
"""Prototype same-edge P4 BAR completion snapshots from individual read sources."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, replace, write_decks


BASE = "f93ca78aa1bf6a8dd782b3ceceb81dd1d6242d26dce885f5582e856554675872"
APP = "hawkeye_native_dma_mailbox.sv"
PCIE = "hawkeye_pcie_native_mailbox.sv"
PAYLOAD = "prepared/native_dma/hawkeye_payload_transport.sv"
CONNECT = "hawkeye_payload_fit.svh"
TOP = f"{PROJECT}.sv"
BENCH = HERE / "bar_completion_sources_tb.sv"
CONTROLS = {
    APP: "f2a35516d40c7a9da1ec182b7d7ce9cca9741caea8b40ef6f8ad10f500bdc339",
    PCIE: "7699ffead2c0e8b98a7cde3ffc2b4971044ca52b44e7ae868ef599ea82f9d56e",
    PAYLOAD: "65035d02d1c2b05e81ce65384ff9b71fd81cac29a5245e5fefae95235b6fcad8",
    CONNECT: "abe04d9206b0ea52a7746c60f98076a6f03c1d9192d7e24f93fcb5fb1c2ede7c",
    TOP: "72a2291c22ea02db743e66032990477811fb1a239d56658e39a502ce658458c3",
}


def application(source):
    source = replace(source, "module hawkeye_native_dma_mailbox (", """module hawkeye_native_dma_mailbox #(
    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0
) (""")
    source = replace(source, "    input  wire [31:0]   mailbox_readdata,", """    input  wire [31:0]   mailbox_readdata,
    input  wire [2:0][31:0] mailbox_read_sources,
    input  wire [2:0]    mailbox_read_select,""")
    source = replace(source, "    logic [31:0] completion_data[2];", "    wire [31:0] completion_payload;")
    source = replace(source, "    function automatic logic [31:0] register_data(input logic [11:0] address);",
                     "    function automatic logic [31:0] local_register_data(input logic [11:0] address);")
    source = replace(source, "            default: return address[11] || (address >= 12'h400 && address < 12'h500) ? mailbox_readdata : 32'd0;",
                     "            default: return 32'd0;")
    source = replace(source, "            next_tx_data[159:128] = completion_data[completion_slot];",
                     "            next_tx_data[159:128] = completion_payload;")
    return replace(source, """    // An incoming BAR read always captures its data in the spare slot.
    // The existing acceptance gate only publishes the slot and header.
    always_ff @(posedge clk) begin
        if (bar_read)
            completion_data[!completion_slot] <= register_data(offset);
    end""", """    wire external_bar_read = offset[11] || bulk_bar;
    if (SPLIT_COMPLETION_SOURCES) begin : split_completion
        wire [31:0] response[2];
        for (genvar bank = 0; bank < 2; bank++) begin : snapshot
            (* preserve *) logic [31:0] local_data, pio_data, h2c_data, c2h_data;
            (* preserve *) logic [3:0] source_select;
            // Only the spare bank samples the sources. The unchanged BAR
            // admission condition publishes it and its header on this edge.
            always_ff @(posedge clk) begin
                if (completion_slot != (bank != 0)) begin
                    local_data <= local_register_data(offset);
                    pio_data <= mailbox_read_sources[0];
                    h2c_data <= mailbox_read_sources[1];
                    c2h_data <= mailbox_read_sources[2];
                    source_select <= {mailbox_read_select & {3{external_bar_read}}, !external_bar_read};
                end
            end
            assign response[bank] = ({32{source_select[0]}} & local_data) |
                                    ({32{source_select[1]}} & pio_data) |
                                    ({32{source_select[2]}} & h2c_data) |
                                    ({32{source_select[3]}} & c2h_data);
        end
        assign completion_payload = response[completion_slot];
    end else begin : combined_completion
        logic [31:0] completion_data[2];
        always_ff @(posedge clk) begin
            if (bar_read)
                completion_data[!completion_slot] <= external_bar_read ? mailbox_readdata : local_register_data(offset);
        end
        assign completion_payload = completion_data[completion_slot];
    end""")


def pci_wrapper(source):
    source = replace(source, "module hawkeye_pcie_native_mailbox (", """module hawkeye_pcie_native_mailbox #(
    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0
) (""")
    source = replace(source, "    input  wire [31:0] bar_readdata,", """    input  wire [31:0] bar_readdata,
    input  wire [2:0][31:0] bar_read_sources,
    input  wire [2:0] bar_read_select,""")
    source = replace(source, "    hawkeye_native_dma_mailbox application (",
                     "    hawkeye_native_dma_mailbox #(.SPLIT_COMPLETION_SOURCES(SPLIT_COMPLETION_SOURCES)) application (")
    return replace(source, ".mailbox_writedata(bar_writedata), .mailbox_readdata(bar_readdata),", """.mailbox_writedata(bar_writedata), .mailbox_readdata(bar_readdata),
        .mailbox_read_sources(bar_read_sources), .mailbox_read_select(bar_read_select),""")


def payload_transport(source):
    source = replace(source, "    output logic [31:0] bar_readdata,", """    output logic [31:0] bar_readdata,
    output logic [1:0][31:0] bar_read_sources,
    output logic [1:0] bar_read_select,""")
    return replace(source, "    assign bar_readdata = h2c_select ? h2c_bar : c2h_bar;", """    assign bar_readdata = h2c_select ? h2c_bar : c2h_bar;
    assign bar_read_sources = {c2h_bar, h2c_bar};
    assign bar_read_select = {c2h_select && !h2c_select, h2c_select};""")


def board_connections(source):
    source = replace(source, "    wire [31:0] payload_readdata;", """    wire [31:0] payload_readdata;
    wire [2:0][31:0] bar_read_sources;
    wire [2:0] bar_read_select;""")
    source = replace(source, "    assign bar_readdata = payload_select ? payload_readdata : pio_bar_readdata;", """    assign bar_readdata = payload_select ? payload_readdata : pio_bar_readdata;
    assign bar_read_sources[0] = pio_bar_readdata;
    assign bar_read_select[0] = !payload_select;""")
    return replace(source, ".bar_readdata(payload_readdata), .bar_selected(payload_select),", """.bar_readdata(payload_readdata), .bar_selected(payload_select),
        .bar_read_sources(bar_read_sources[2:1]), .bar_read_select(bar_read_select[2:1]),""")


def board_top(source):
    source = replace(source, "    hawkeye_pcie_native_mailbox pcie (",
                     "    hawkeye_pcie_native_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1)) pcie (")
    return replace(source, "        .bar_readdata(bar_readdata),", "        .bar_readdata(bar_readdata), .bar_read_sources, .bar_read_select,")


def sources(project):
    _, control = checked_deck(project, BASE)
    if {name: digest(control[name]) for name in CONTROLS} != CONTROLS:
        raise ValueError("expected the exact routed f93 P4 completion stack")
    transforms = {APP: application, PCIE: pci_wrapper, PAYLOAD: payload_transport, CONNECT: board_connections, TOP: board_top}
    return {name: transform(control[name].decode()).encode() for name, transform in transforms.items()}


def stage(project, output):
    changes = sources(project)
    output.mkdir()
    for name, data in changes.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    evidence = {"scope": "P4 split BAR completion read-source capture RTL overlay", "parent_base_id": BASE,
                "physical_hardware": False, "routed_timing_verified": False, "control_sha256": CONTROLS,
                "candidate_sha256": {name: digest(data) for name, data in changes.items()}}
    (output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(output / "result.json")


def pair(control, output, directed):
    decks = {name: checked_deck(control / name, BASE) for name in ("model-project", "fit-project")}
    model = control / "model-project"
    changes = sources(model)
    proof = json.loads(directed.read_text())
    fingerprints = {name: digest(data) for name, data in changes.items()}
    if changes != sources(control / "fit-project") or (proof.get("parent_base_id") != BASE or
            proof.get("control_sha256") != CONTROLS or proof.get("candidate_sha256") != fingerprints or
            proof.get("testbench_sha256") != digest(BENCH.read_bytes()) or proof["checks"]["accepted"] < 450 or
            proof["checks"]["accepted"] != proof["checks"]["retired"] + proof["checks"]["interrupted_pending"]):
        raise ValueError("the directed P4 completion proof does not bind the exact paired source overlay")
    identity = {**decks["fit-project"][0]["base_id_preimage"], "parent": BASE,
                "p4_bar_completion_read_sources_sha256": fingerprints,
                "p4_bar_completion_source_compare_sha256": digest(directed.read_bytes())}
    base = write_decks(output, decks, changes, identity)
    preparation = {}
    for name in decks:
        checked_deck(output / name, base)
        preparation[name] = digest((output / name / "preparation.json").read_bytes())
    evidence = {"scope": "paired P4 split BAR completion model and fit sources", "base_id": base,
                "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
                "preparation_sha256": preparation, "source_identity": identity}
    (output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--directed-receipt", type=Path, help="generate paired decks from the f93 candidate directory")
    args = parser.parse_args()
    if args.directed_receipt:
        pair(args.project.resolve(), args.output.resolve(), args.directed_receipt.resolve())
    else:
        stage(args.project.resolve(), args.output.resolve())
