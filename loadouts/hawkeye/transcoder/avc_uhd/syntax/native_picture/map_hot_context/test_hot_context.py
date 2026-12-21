#!/usr/bin/env python3
"""Validate the distributed I16 SIG/LAST bank and the same-edge residual bridge."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess

from stage_hot_context import bridge


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
CONTROL = HERE.parent / "map_turnover/sony-au0-i16-map-turnover-vcl4.json"
BRIDGE = "avc_cabac_residual_context.sv"
TOP = "map_hot_context_tb"
RESULT = "sony-au0-map-hot-context-directed.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control_bridge", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    original = json.loads(CONTROL.read_text())
    require(digest(args.control_bridge) == original["source_sha256"][BRIDGE], "map turn bridge does not match the sealed control")
    maps = original["map_attribution"]
    dc_follow, ac_follow = maps["dc_map_turnovers"], maps["ac_map_turnovers"]
    cbf = maps["dc_map_requests"] + maps["ac_map_requests"] - dc_follow - ac_follow
    require((cbf, dc_follow + ac_follow) == (54111, 750024) and maps["same_edge_arithmetic_issues"] == 0,
            "sealed native request counts do not match the SIG/LAST design scope")
    args.output.mkdir(mode=0o700)
    staged = args.output / BRIDGE
    staged.write_text(bridge(args.control_bridge.read_text()))
    sources = (staged, HERE / "avc_sony_i16_map_hot_context.sv", HERE / f"{TOP}.sv")
    tools = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = tools["resolve_tool"](args.verilator)
    with (args.output / "build.log").open("xb") as log:
        subprocess.run([verilator, "--binary", "--timing", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.output / "obj", "--top-module", TOP, *sources],
                       env=tools["verilator_environment"](verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=140)
    trace = subprocess.check_output([args.output / "obj" / f"V{TOP}"], cwd=args.output, text=True, timeout=30)
    (args.output / "test.log").write_text(trace)
    expected = ("MAP_HOT_CONTEXT_PASS entries=58 range_fenceposts=4 cold_misses=1 warm_turnover=1 forwarding_priority=1 "
                "held_command=1 stalled_response=1 error_suppression=1 reset_invalidated=1")
    require(expected in trace.splitlines(), "hot context test did not report the required directed coverage")
    result = {"schema": "hawkeye-sony-au0-i16-map-hot-context-directed-v1", "physical": False, "joined_native_slice": False,
              "control_receipt_sha256": digest(CONTROL), "control_bridge_sha256": digest(args.control_bridge),
              "sig_indices_inclusive": [105, 133], "last_indices_inclusive": [166, 194],
              "state_and_valid_bits": 464, "native_control_request_attribution": {"initial_cbf": cbf,
                  "dc_sig_last": dc_follow, "ac_sig_last": ac_follow, "unhidden_sig_last_reads": dc_follow + ac_follow},
              "test_log_sha256": digest(args.output / "test.log"),
              "sources_sha256": {path.name: digest(path) for path in (*sources, HERE / "stage_hot_context.py")}}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(expected)


if __name__ == "__main__":
    main()
