#!/usr/bin/env python3
"""Stage the isolated shared EOP capture from the exact e049 P1 sources."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import paired_sources, sha
from stage_q116_shared_hip_rx import APP, CONNECT, PAYLOAD, PCIE, TOP


BASE = "e0494d26ad3ecaa6b4178439f083b6f4e28f60469b742ceab256f0ea8179e218"
STA_SHA256 = "2718f5fa64321ab5d3483f6b37c28739b01b682bb67c71e241cefa72b88f7fc1"
TARGET = "pcie|shared_rx_capture.eop_q"
HIP = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|"
OLD = "payload_dma|rx_sample_eop"


def controls(paired):
    base, preps, _ = paired_sources(paired)
    if base != BASE:
        raise ValueError("expected exact e049 P1 fit and model sources")
    return paired / "model-project", preps["model-project"]["direct_files"]


def sources(model):
    before = {name: (model / name).read_text() for name in (PCIE, APP, PAYLOAD, CONNECT, TOP)}
    pcie = replace(before[PCIE], "    parameter bit SHARED_RX_CAPTURE = 1'b0\n",
                   "    parameter bit SHARED_RX_CAPTURE = 1'b0,\n    parameter bit SHARED_RX_EOP_CAPTURE = 1'b0\n")
    pcie = replace(pcie, "    wire [255:0] received_data;", """    wire [255:0] received_data;
    wire received_eop;
    localparam bit RX_EOP_CAPTURED = SHARED_RX_CAPTURE && SHARED_RX_EOP_CAPTURE;""")
    pcie = replace(pcie, """        (* preserve, dont_replicate *) logic [255:0] data_q;
        always_ff @(posedge core_clk) data_q <= rx_data;
        assign received_data = data_q;
    end else begin : raw_rx
        assign received_data = rx_data;
    end""", """        (* preserve, dont_replicate *) logic [255:0] data_q;
        (* preserve, dont_replicate *) logic eop_q;
        always_ff @(posedge core_clk) data_q <= rx_data;
        if (RX_EOP_CAPTURED) begin : eop_capture
            // Match the unconditional capture used by both receive consumers.
            always_ff @(posedge core_clk) eop_q <= rx_eop;
            assign received_eop = eop_q;
        end else begin : raw_eop
            assign received_eop = rx_eop;
        end
        assign received_data = data_q;
    end else begin : raw_rx
        assign received_data = rx_data;
        assign received_eop = rx_eop;
    end""")
    pcie = replace(pcie, "{rx_valid, rx_sop, rx_eop, rx_error, received_data};",
                   "{rx_valid, rx_sop, received_eop, rx_error, received_data};")
    pcie = replace(pcie, "    hawkeye_native_dma_mailbox #(.RX_DATA_CAPTURED(SHARED_RX_CAPTURE)) application (",
                   "    hawkeye_native_dma_mailbox #(.RX_DATA_CAPTURED(SHARED_RX_CAPTURE),\n"
                   "                                 .RX_EOP_CAPTURED(RX_EOP_CAPTURED)) application (")
    pcie = replace(pcie, ".rx_valid(rx_valid), .rx_sop(rx_sop), .rx_eop(rx_eop), .rx_error(rx_error),",
                   ".rx_valid(rx_valid), .rx_sop(rx_sop), .rx_eop(received_eop), .rx_error(rx_error),")

    app = replace(before[APP], "    parameter bit RX_DATA_CAPTURED = 1'b0\n",
                  "    parameter bit RX_DATA_CAPTURED = 1'b0,\n    parameter bit RX_EOP_CAPTURED = 1'b0\n")
    app = replace(app, "    // Sample the receive qualifiers at the data bank's capture edge.",
                  """    if (RX_EOP_CAPTURED) begin : shared_rx_eop
        assign rx_eop_q = rx_eop;
    end else begin : private_rx_eop
        always_ff @(posedge clk) rx_eop_q <= rx_eop;
    end

    // Sample the remaining receive qualifiers at the data bank's capture edge.""")
    app = replace(app, "        rx_eop_q <= rx_eop;\n", "")

    payload = replace(before[PAYLOAD], "    parameter bit RX_DATA_CAPTURED = 1'b0\n",
                      "    parameter bit RX_DATA_CAPTURED = 1'b0,\n    parameter bit RX_EOP_CAPTURED = 1'b0\n")
    payload = replace(payload, """    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_eop, rx_sample_error} <= {rx_sop, rx_eop, rx_error};
    end""", """    if (RX_EOP_CAPTURED) begin : shared_rx_eop
        assign rx_sample_eop = rx_eop;
    end else begin : private_rx_eop
        always_ff @(posedge core_clk) rx_sample_eop <= rx_eop;
    end

    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_error} <= {rx_sop, rx_error};
    end""")
    connect = replace(before[CONNECT], ".RX_DATA_CAPTURED(1'b1)) payload_dma (",
                      ".RX_DATA_CAPTURED(1'b1), .RX_EOP_CAPTURED(1'b1)) payload_dma (")
    top = replace(before[TOP], ".SHARED_RX_CAPTURE(1'b1)) pcie (",
                  ".SHARED_RX_CAPTURE(1'b1), .SHARED_RX_EOP_CAPTURE(1'b1)) pcie (")
    return {name: content.encode() for name, content in
            zip((PCIE, APP, PAYLOAD, CONNECT, TOP), (pcie, app, payload, connect, top), strict=True)}


def verify_routed_evidence(report):
    data = report.read_bytes()
    if sha(data) != STA_SHA256:
        raise ValueError("expected the exact routed e049 TimeQuest report")
    text = data.decode(errors="strict")
    endpoints = {OLD, f"{OLD}~DUPLICATE", "pcie|application|bar0_q", f"{HIP}currentspeed_r[1]"}
    rows = {}
    for line in text.splitlines():
        if not line.startswith("; -") or f"{HIP}wys~pld_clk.reg" not in line:
            continue
        fields = [value.strip() for value in line.split(";")]
        if len(fields) >= 11 and fields[3] in endpoints and fields[9] == "Slow 900mV 0C Model":
            rows[fields[3]] = float(fields[1])
    expected = {OLD: -0.032, f"{OLD}~DUPLICATE": -0.030,
                "pcie|application|bar0_q": -0.170, f"{HIP}currentspeed_r[1]": -0.338}
    if rows != expected or not re.search(r"\|wys\|rx_st_eop\[0\]", text):
        raise ValueError("e049 HIP direct timing summary differs from the exact witness")
    return rows


def stage(paired, output):
    model, hashes = controls(paired)
    report = paired / "fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
    arcs = verify_routed_evidence(report)
    changes = sources(model)
    output.mkdir(mode=0o700)
    for name, content in changes.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    result = {"scope": "Source-only P1 e049 shared HIP EOP first-stage capture",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
              "control_sta_sha256": STA_SHA256, "control_direct_hip_setup_ns_at_slow_0c": arcs,
              "source_port": "rx_st_eop[0]", "intended_capture_target": TARGET,
              "retired_logical_eop_captures": ["pcie|application|rx_eop_q", OLD],
              "remaining_control_qualifier": "pcie|application|bar0_q",
              "remaining_control_periphery_status": f"{HIP}currentspeed_r[1]",
              "control_source_sha256": {name: hashes[name] for name in changes},
              "candidate_source_sha256": {name: sha(content) for name, content in changes.items()}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.paired, args.output)
