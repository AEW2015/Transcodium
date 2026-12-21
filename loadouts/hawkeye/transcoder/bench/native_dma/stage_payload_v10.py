#!/usr/bin/env python3
"""Stage the isolated V10 native-payload FPGA sources and directed unit test."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "shell"))
from prepare_native_mailbox import replace_once


H2C = "prepared/native_dma/hawkeye_dma_h2c.sv"
READ_WINDOW = "prepared/emif/hawkeye_emif_read_window.sv"
READ_WINDOW_SHA256 = "71e6a039e9611fb399be32db0b76a36c53d3faf6d21f4f6deced38e0971f0385"
TOP = "hawkeye_prores_av1_fit.sv"
V9_ID = "f7cf20800a6bd9cd636d6149228835d1a762308ba098fefb3c901ef7d8d94ba5"


def digest(data):
    return sha256(data).hexdigest()


def h2c_retime(source):
    changes = [
        ("    logic [63:0] next_source;", """    // Legal source addresses and request lengths count 32-byte lines.
    logic [58:0] next_source_line;"""),
        ("    logic [8:0] issued_request_bytes;\n    logic [6:0] expected_lower_address;",
         """    logic [2:0] issued_request_lines;
    logic [2:0] expected_completion_index;"""),
        ("    wire [64:0] host_end = {1'b0, cmd_host_base} + {32'd0, padded_length};",
         """    wire [59:0] host_end_line = {1'b0, cmd_host_base[63:5]} + {32'd0, padded_length[32:5]};
    wire [63:0] request_address = {next_source_line, 5'd0};"""),
        ("cmd_host_base[4:0] == 0 && !host_end[64]", "cmd_host_base[4:0] == 0 && !host_end_line[59]"),
        ("next_source[6:0]};", "next_source_line[1:0], 5'd0};"),
        ("rx_tlp[70:64] == expected_lower_address &&",
         "rx_tlp[70:68] == expected_completion_index && rx_tlp[67:64] == 0 &&"),
        ("next_source[31:0], next_source[63:32],", "request_address[31:0], request_address[63:32],"),
        ("next_source <= 0;", "next_source_line <= 0;"),
        ("issued_request_bytes <= 0;", "issued_request_lines <= 0;"),
        ("expected_lower_address <= 0;", "expected_completion_index <= 0;"),
        ("next_source <= cmd_host_base;", "next_source_line <= cmd_host_base[63:5];"),
        ("issued_request_bytes <= request_bytes;", "issued_request_lines <= request_writes;"),
        ("expected_lower_address <= next_source[6:0];",
         "expected_completion_index <= {next_source_line[1:0], 1'b0};"),
        ("expected_lower_address <= expected_lower_address + 7'd16;",
         "expected_completion_index <= expected_completion_index + 3'd1;"),
        ("expected_lower_address <= expected_lower_address + {continuation[2:0], 4'd0};",
         "expected_completion_index <= expected_completion_index + continuation[2:0];"),
        ("next_source <= next_source + {55'd0, issued_request_bytes};",
         "next_source_line <= next_source_line + {56'd0, issued_request_lines};"),
        ("padded_left <= padded_left - {23'd0, issued_request_bytes};",
         "padded_left <= padded_left - {24'd0, issued_request_lines, 5'd0};"),
    ]
    for before, after in changes:
        source = replace_once(source, before, after)
    if re.search(r"\b(?:next_source|issued_request_bytes|expected_lower_address)\b", source):
        raise ValueError("legacy byte-addressed H2C state is still present")
    return source


def stage(v9, emif_donor, output):
    if output.parent != v9.parent:
        raise ValueError("V10 must be a sibling of V9 so QSF relative paths retain their targets")
    old_receipt = (v9 / "preparation.json").read_bytes()
    old = json.loads(old_receipt)
    if old["expected_base_id"] != V9_ID:
        raise ValueError("expected the exact routed native V9 baseline")
    local, external = {}, {}
    for name, expected in old["direct_files"].items():
        source = v9 / name
        data = source.read_bytes()
        if digest(data) != expected:
            raise ValueError(f"V9 source differs from pinned bytes: {name}")
        if ".." in Path(name).parts:
            external[name] = expected
        else:
            local[name] = data
    if digest(local[H2C]) != old["frozen_h2c_sha256"]:
        raise ValueError("V9 H2C provenance no longer agrees")
    staged_read = emif_donor.read_bytes()
    if digest(staged_read) != READ_WINDOW_SHA256:
        raise ValueError("EMIF preflight source differs from the physically exact read-window donor")
    local[H2C] = h2c_retime(local[H2C].decode()).encode()
    local[READ_WINDOW] = staged_read
    local[TOP] = replace_once(local[TOP].decode(), V9_ID, "0" * 64).encode()
    pinned = {**external, **{name: digest(data) for name, data in local.items()}}
    build_id = digest(json.dumps(pinned, sort_keys=True, separators=(",", ":")).encode())
    local[TOP] = replace_once(local[TOP].decode(), "BASE_ID = 256'h" + "0" * 64, "BASE_ID = 256'h" + build_id).encode()
    pinned[TOP] = digest(local[TOP])

    test = HERE / "hawkeye_dma_h2c_tb.sv"
    extra = HERE / "hawkeye_payload_v10_extra.svh"
    anchor = "        pcie_delay = 150;"
    directed = replace_once(test.read_text(), anchor, extra.read_text() + "\n" + anchor)
    output.mkdir()
    for name, data in local.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for name, expected in pinned.items():
        if digest((output / name).read_bytes()) != expected:
            raise ValueError(f"staged project verification failed: {name}")
    test_dir = output / "v10-checks"
    test_dir.mkdir()
    (test_dir / test.name).write_text(directed)
    receipt = {
        **old,
        "scope": "native V10 source-only fit candidate with H2C line addressing and staged EMIF read preflight",
        "base_project": v9.name, "expected_base_id": build_id, "parent_base_id": old["expected_base_id"],
        "parent_manifest_sha256": digest(old_receipt), "frozen_h2c_sha256": pinned[H2C],
        "emif_read_window_donor": str(emif_donor), "emif_read_window_sha256": READ_WINDOW_SHA256,
        "direct_files": pinned,
        "h2c_directed_pins": {str(test): digest(test.read_bytes()), str(extra): digest(extra.read_bytes()),
                            test.name: digest(directed.encode())},
        "v9_residual_setup_ns": {"pcie": -1.234, "pcie_tns": -332.840, "bank_a": -1.206,
                                 "codec": -0.278, "bank_b": -0.021},
        "quartus_run": False, "hardware_run": False,
    }
    (output / "preparation.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "preparation.json", build_id, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v9", type=Path)
    parser.add_argument("emif_donor", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.v9.resolve(strict=True), args.emif_donor.resolve(strict=True), args.output.resolve())
