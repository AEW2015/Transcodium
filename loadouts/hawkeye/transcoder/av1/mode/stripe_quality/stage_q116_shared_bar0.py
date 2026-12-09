#!/usr/bin/env python3
"""Stage the e049 BAR0 qualifier at the existing shared receive data bank."""

from argparse import ArgumentParser
import json
from pathlib import Path

from replay_wide_av1_transport import replace
from stage_p1_wide_av1 import sha
from stage_q116_shared_eop import APP, BASE, PCIE, STA_SHA256, TOP, controls, sources as eop_sources, verify_routed_evidence


OLD = "pcie|application|bar0_q"
TARGET = "pcie|shared_rx_capture.bar0_q"
PORT = "rx_st_bardec1[0]"


def sources(model, *, with_eop=False):
    changes = eop_sources(model) if with_eop else {}
    before = {name: (changes[name] if name in changes else (model / name).read_bytes()).decode()
              for name in (PCIE, APP, TOP)}

    pcie = replace(before[PCIE], "    parameter bit SHARED_RX_CAPTURE = 1'b0",
                   "    parameter bit SHARED_RX_BAR0_CAPTURE = 1'b0,\n    parameter bit SHARED_RX_CAPTURE = 1'b0")
    pcie = replace(pcie, "    wire [255:0] received_data;", """    wire [255:0] received_data;
    wire received_bar0;
    localparam bit RX_BAR0_CAPTURED = SHARED_RX_CAPTURE && SHARED_RX_BAR0_CAPTURE;""")
    pcie = replace(pcie, "        always_ff @(posedge core_clk) data_q <= rx_data;", """        always_ff @(posedge core_clk) data_q <= rx_data;
        (* preserve, dont_replicate *) logic bar0_q;
        if (RX_BAR0_CAPTURED) begin : bar0_capture
            always_ff @(posedge core_clk) bar0_q <= rx_bar[0];
            assign received_bar0 = bar0_q;
        end else begin : raw_bar0
            assign received_bar0 = rx_bar[0];
        end""")
    pcie = replace(pcie, """    end else begin : raw_rx
        assign received_data = rx_data;""", """    end else begin : raw_rx
        assign received_data = rx_data;
        assign received_bar0 = rx_bar[0];""")
    pcie = replace(pcie, "hawkeye_native_dma_mailbox #(.RX_DATA_CAPTURED(SHARED_RX_CAPTURE)",
                   "hawkeye_native_dma_mailbox #(.RX_BAR0_CAPTURED(RX_BAR0_CAPTURED), .RX_DATA_CAPTURED(SHARED_RX_CAPTURE)")
    pcie = replace(pcie, ".rx_bar(rx_bar), .rx_data(received_data)",
                   ".rx_bar({rx_bar[7:1], received_bar0}), .rx_data(received_data)")

    app = replace(before[APP], "    parameter bit RX_DATA_CAPTURED = 1'b0",
                  "    parameter bit RX_BAR0_CAPTURED = 1'b0,\n    parameter bit RX_DATA_CAPTURED = 1'b0")
    app = replace(app, "        bar0_q <= rx_bar[0];\n", "")
    app = replace(app, "    wire [31:0] dw0 = rx_sample[31:0];", """    if (RX_BAR0_CAPTURED) begin : shared_bar0
        assign bar0_q = rx_bar[0];
    end else begin : private_bar0
        always_ff @(posedge clk) bar0_q <= rx_bar[0];
    end

    wire [31:0] dw0 = rx_sample[31:0];""")
    top = replace(before[TOP], "hawkeye_pcie_native_mailbox #(.SHARED_RX_CAPTURE(1'b1)",
                  "hawkeye_pcie_native_mailbox #(.SHARED_RX_BAR0_CAPTURE(1'b1), .SHARED_RX_CAPTURE(1'b1)")
    changes.update({PCIE: pcie.encode(), APP: app.encode(), TOP: top.encode()})
    return changes


def stage(paired, output, *, with_eop=False):
    model, hashes = controls(paired)
    report = paired / "fit-project/output_files/hawkeye_prores_av1_fit.sta.rpt"
    arcs = verify_routed_evidence(report)
    text = report.read_text()
    start = text.index(f"; To Node                         ; {OLD}")
    witness = text[start:text.index("; Data Required Path", start)]
    if f"|wys|{PORT}" not in witness:
        raise ValueError("e049 BAR0 timing witness does not include the exact HIP source port")
    changes = sources(model, with_eop=with_eop)
    output.mkdir(mode=0o700)
    for name, content in changes.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    result = {"scope": "Source-only P1 e049 BAR0 qualifier capture",
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_verified": False,
              "control_sta_sha256": STA_SHA256, "control_direct_bar0_setup_ns_at_slow_0c": arcs[OLD],
              "source_port": PORT, "old_capture_target": OLD, "intended_capture_target": TARGET,
              "shared_eop_included": with_eop,
              "control_source_sha256": {name: hashes[name] for name in changes},
              "candidate_source_sha256": {name: sha(content) for name, content in changes.items()}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--with-eop", action="store_true")
    args = parser.parse_args()
    stage(args.paired, args.output, with_eop=args.with_eop)
