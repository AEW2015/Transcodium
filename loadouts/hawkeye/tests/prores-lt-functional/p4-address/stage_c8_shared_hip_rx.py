#!/usr/bin/env python3
"""Capture each P4 HIP payload and its ungated qualifiers once beside the endpoint."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import checked_deck, digest, replace


BASE = "419269854ff16131ccca266f8cd9e8dfedff9dbb966fabc3f65a747c78057676"
PCIE = "hawkeye_pcie_native_mailbox.sv"
APP = "hawkeye_native_dma_mailbox.sv"
PAYLOAD = "prepared/native_dma/hawkeye_payload_transport.sv"
CONNECT = "hawkeye_payload_fit.svh"
TOP = "hawkeye_prores_av1_fit.sv"
SHARED = "pcie|shared_rx_capture."


def sources(original):
    pcie = replace(original[PCIE].decode(), "    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0\n",
                   "    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0,\n    parameter bit SHARED_RX_CAPTURE = 1'b0\n")
    pcie = replace(pcie, """    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, rx_sop, rx_eop, rx_error, rx_data};""", """    wire [255:0] received_data;
    wire received_sop, received_eop, received_error, received_bar0;
    if (SHARED_RX_CAPTURE) begin : shared_rx_capture
        // Keep one first-stage bank at the HIP. Each consumer still samples
        // valid with its own reset policy on the same edge as this bank.
        (* preserve, dont_replicate *) logic [255:0] data_q;
        (* preserve, dont_replicate *) logic sop_q, eop_q, error_q, bar0_q;
        always_ff @(posedge core_clk) begin
            data_q <= rx_data;
            {sop_q, eop_q, error_q, bar0_q} <= {rx_sop, rx_eop, rx_error, rx_bar[0]};
        end
        assign {received_sop, received_eop, received_error, received_bar0, received_data} =
               {sop_q, eop_q, error_q, bar0_q, data_q};
    end else begin : private_rx_capture
        assign {received_sop, received_eop, received_error, received_bar0, received_data} =
               {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data};
    end
    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, received_sop, received_eop, received_error, received_data};""")
    pcie = replace(pcie, "    hawkeye_native_dma_mailbox #(.SPLIT_COMPLETION_SOURCES(SPLIT_COMPLETION_SOURCES)) application (",
                   "    hawkeye_native_dma_mailbox #(.SPLIT_COMPLETION_SOURCES(SPLIT_COMPLETION_SOURCES),\n"
                   "                                 .RX_PAYLOAD_CAPTURED(SHARED_RX_CAPTURE)) application (")
    pcie = replace(pcie, """        .rx_valid(rx_valid), .rx_sop(rx_sop), .rx_eop(rx_eop), .rx_error(rx_error),
        .rx_bar(rx_bar), .rx_data(rx_data), .tx_ready(legacy_issue), .tx_valid(legacy_valid),""", """        .rx_valid(rx_valid), .rx_sop(received_sop), .rx_eop(received_eop), .rx_error(received_error),
        .rx_bar({rx_bar[7:1], received_bar0}), .rx_data(received_data), .tx_ready(legacy_issue), .tx_valid(legacy_valid),""")

    application = replace(original[APP].decode(), "    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0\n",
                          "    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0,\n    parameter bit RX_PAYLOAD_CAPTURED = 1'b0\n")
    application = replace(application, """    // Pipeline the Hard IP pins before decoding TLPs in fabric.
    always_ff @(posedge clk) begin
        rx_sample <= rx_data[159:0];
        rx_valid_q <= rx_valid && !reset;
        rx_sop_q <= rx_sop;
        rx_eop_q <= rx_eop;
        rx_error_q <= rx_error;
        bar0_q <= rx_bar[0];
    end""", """    always_ff @(posedge clk) rx_valid_q <= rx_valid && !reset;
    if (RX_PAYLOAD_CAPTURED) begin : shared_rx_payload
        assign {rx_sop_q, rx_eop_q, rx_error_q, bar0_q, rx_sample} =
               {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data[159:0]};
    end else begin : private_rx_payload
        always_ff @(posedge clk)
            {rx_sop_q, rx_eop_q, rx_error_q, bar0_q, rx_sample} <=
            {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data[159:0]};
    end""")

    payload = replace(original[PAYLOAD].decode(), "    parameter int MEMORY_BANKS = 2\n",
                      "    parameter int MEMORY_BANKS = 2,\n    parameter bit RX_PAYLOAD_CAPTURED = 1'b0\n")
    payload = replace(payload, """    // Register the native Hard IP RX pins before decoding the CplD fields.
    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <= {rx_sop, rx_eop, rx_error, rx_tlp};
    end""", """    always_ff @(posedge core_clk) rx_sample_valid <= reset_n && rx_valid;
    if (RX_PAYLOAD_CAPTURED) begin : shared_rx_payload
        assign {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} = {rx_sop, rx_eop, rx_error, rx_tlp};
    end else begin : private_rx_payload
        always_ff @(posedge core_clk)
            {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <= {rx_sop, rx_eop, rx_error, rx_tlp};
    end""")
    connect = replace(original[CONNECT].decode(), "    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1)) payload_dma (",
                      "    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1),\n"
                      "                                 .RX_PAYLOAD_CAPTURED(1'b1)) payload_dma (")
    top = replace(original[TOP].decode(), "    hawkeye_pcie_native_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1)) pcie (",
                  "    hawkeye_pcie_native_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1), .SHARED_RX_CAPTURE(1'b1)) pcie (")
    return {name: content.encode() for name, content in
            zip((PCIE, APP, PAYLOAD, CONNECT, TOP), (pcie, application, payload, connect, top), strict=True)}


def stage(project, output):
    _, original = checked_deck(project, BASE)
    changed = sources(original)
    output.mkdir()
    for name, content in changed.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    result = {"scope": "P4 shared HIP RX payload and qualifier source staging", "parent_base_id": BASE,
              "physical_hardware": False, "routed_timing_measured": False,
              "control_sha256": {name: digest(original[name]) for name in changed},
              "candidate_sha256": {name: digest(content) for name, content in changed.items()}}
    with (output / "result.json").open("x") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.project, args.output)
