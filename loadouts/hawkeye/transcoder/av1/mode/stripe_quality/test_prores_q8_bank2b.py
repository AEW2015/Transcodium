#!/usr/bin/env python3
"""Check native Q8 data and fences through the existing Bank 2B writer."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from test_prores_luma_column_raster import HERE, NATIVE_SOURCES, digest, simulation
from test_prores_q8_luma_frame import FILTER


TOP = "prores_q8_bank2b_replay"
FILTER_RECEIPT = HERE / "prores-q8-luma-frame-result.json"
WRITER = {
    "prores_half_nv12_bank2b.sv": "6ac7959bbab3e23384a1b565a8120a1e6f1584dc9de34dfe11d13d3c77f5c4aa",
    "p1-stripe/prores_nv12_stripe_fences.sv": "6d7db66ba17c25c7c40d336aebd312f23f3dbe8cd0c75603b21cc1f0b306db8d",
}


def main():
    parser = ArgumentParser(description=__doc__)
    local_path = lambda value: Path(value).resolve()
    parser.add_argument("output", type=local_path)
    parser.add_argument("native_project", type=local_path)
    parser.add_argument("filter_work", type=local_path, help="Private output of test_prores_q8_luma_frame.py")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if digest(args.filter_work / "result.json") != digest(FILTER_RECEIPT):
        raise ValueError("private filter reference does not match the sealed original Q8 replay")
    baseline = json.loads(FILTER_RECEIPT.read_text())
    packet, reference = args.filter_work / "private-first.icpf", args.filter_work / "private-reference.yuv"
    if digest(packet) != baseline["first_packet_sha256"] or digest(reference) != baseline["fixed_point_reference_sha256"]:
        raise ValueError("original camera packet or fixed-point reference changed")
    deck = args.native_project / "codec-rtl"
    exact = [deck / f"{name}.sv" for name in NATIVE_SOURCES[:-1]] + [HERE / name for name in FILTER]
    if {name.name: digest(name) for name in exact} != baseline["rtl_sha256"]:
        raise ValueError("native decoder and Q8 sources differ from the original replay")
    if {name: digest(deck / name) for name in WRITER} != WRITER:
        raise ValueError("surface writer or fence sources differ from the exact paired model")

    args.output.mkdir(mode=0o700)
    helpers = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    environment = helpers["verilator_environment"](verilator)
    new = [HERE / name for name in ("q8_luma_raster_columns.sv", f"{TOP}.sv", f"{TOP}_tb.cpp")]
    rtl = (*exact, *(deck / name for name in WRITER), *new)
    # The pinned fence source has a mixed-width credit comparison and a constant lower bound for stripe zero.
    warnings = ("-Wno-WIDTHEXPAND", "-Wno-UNSIGNED")
    tests = simulation(args.output / "rtl", verilator, environment, TOP, rtl, "PRORES_Q8_BANK2B_EXACT",
                       packet, reference, cases=3, warnings=warnings)
    expected = [(0, 0, 17, 1, 0), (1, 0, 17, 1, 0), (1, 1, 16, 0, 242)]
    if [tuple(case[key] for key in ("stalls", "final_b_error", "fences", "published", "final_status")) for case in tests] != expected:
        raise ValueError("complete success, channel stalls, or the last response failure coverage is missing")
    for case in tests:
        case["fence_cycles"] = [case.pop(f"fence{i}") for i in range(17)]
    result = {"scope": "Original native ProRes + Q8 into the existing Bank 2B writer and stripe fences", "physical": False,
              "camera_q8_receipt_sha256": digest(FILTER_RECEIPT), "native_writer_sources_sha256": WRITER,
              "first_packet_sha256": baseline["first_packet_sha256"], "fixed_point_reference_sha256": baseline["fixed_point_reference_sha256"],
              "adapter_stage_sha256": {path.name: digest(path) for path in new}, "live_adapter_bytes": 15360,
              "declared_adapter_bytes": 16384, "verilator_warnings": warnings,
              "coverage": dict(zip(("ready", "stalled", "failed_last_response"), tests, strict=True))}
    (args.output / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
