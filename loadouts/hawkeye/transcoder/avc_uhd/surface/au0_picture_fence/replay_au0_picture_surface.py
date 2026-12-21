#!/usr/bin/env python3
"""Replay captured original Sony AU0 blocks through the eight-slice I420 fence."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
AVC = SURFACE.parent
sys.path.insert(0, str(SURFACE))
from replay_i420_store import FRAME_BYTES, digest


TOP = "avc_uhd_au0_picture_surface"
REFERENCE = AVC / "reference/sony-first-i-picture.json"
CAPTURE = AVC / "syntax/native_picture/sony-native-i-picture.json"
CONTEXT = AVC / "syntax/native_picture/context_handoff/sony-au0-context-handoff.json"
PRIOR_SURFACE = SURFACE / "au0_publication/sony-au0-vcl1-surface-publication.json"
PRIOR_WRITERS = SURFACE / "sony-i420-slice-writers.json"
DRIVER = SURFACE / "i420_slice_writers_tb.cpp"
EARLIER = (SURFACE / "avc_uhd_i420_store.sv", SURFACE / "au0_publication/avc_uhd_i420_chunk_adapter.sv",
           SURFACE / "au0_publication/avc_uhd_au0_surface.sv")
FIRST = [0, 3840, 7920, 12000, 16080, 20160, 24240, 28320]
RESULT = "sony-au0-picture-surface-fence.json"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def prepare_modes(source, output, native, reference):
    observed = native["native_slice_boundaries"]
    expected = reference["slices"]
    require(len(observed) == len(expected) == 8 and [item["first_mb"] for item in observed] == FIRST,
            "first macroblocks differ from the eight-lane inventory")
    require(sum(item["macroblocks"] for item in observed) == 32400, "AU0 macroblock count differs")
    with source.open() as vectors, output.open("x") as fixture:
        for actual, stock in zip(observed, expected, strict=True):
            require(actual["picked_source_terminate_bin"] == 1 and
                    all(actual[key] == stock[key] for key in ("first_mb", "actual_end_mb", "macroblocks", "intra8", "intra16")),
                    "native AU0 boundaries or transform modes differ from the independent reference")
            header = vectors.readline().split()
            require(int(header[0]) == 0 and int(header[1]) == stock["first_mb"] and
                    int(header[-1]) == stock["macroblocks"], "vector range differs from the original VCL")
            modes = [int(vectors.readline().split()[0]) for _ in range(stock["macroblocks"])]
            require(set(modes) == {0, 1} and modes.count(1) == stock["intra8"], "original slice transform mix differs")
            fixture.write(" ".join(map(str, modes)) + "\n")
        require(not vectors.read().strip(), "extra vectors outside the original AU0 slices")


def stage_driver(source):
    text = source.read_text().replace("Vavc_uhd_i420_slice_writers", f"V{TOP}")
    text = text[:text.index("void offer(")] + text[text.index("struct WriteModel"):text.index("void replay(")]
    text = text.replace("dut.bid = i;", "dut.bid = ((dut.done_epoch & 15) << 3) | i;")
    text = text.replace("if (dut.bvalid) {", "if (dut.bvalid && (dut.bid >> 3) == (dut.done_epoch & 15)) {")
    text = text.replace("const auto i = dut.bid;", "const auto i = dut.bid & 7;")
    text = text.replace("held_address->lane == dut.awid", "held_address->lane == (dut.awid & 7)")
    text = text.replace("const Address offered{dut.awaddr, dut.awid};", '''require((dut.awid >> 3) == (dut.done_epoch & 15), "AW omitted the active picture's epoch");
            const Address offered{dut.awaddr, unsigned(dut.awid & 7)};''')
    return text + '#include "picture_replay.inc"\n'


def check_resources(output):
    available = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                     if line.startswith("MemAvailable:")) * 1024
    require(available >= 12 * (1 << 30), "reserve 12 GiB available RAM before compiling the eight writers")
    require(shutil.disk_usage(output).free >= 6 * (1 << 30), "reserve 6 GiB disk before compiling the eight writers")


def build(output, verilator):
    check_resources(output)
    driver = output / f"{TOP}.cpp"
    driver.write_text(stage_driver(DRIVER))
    include = HERE / "picture_replay.inc"
    shutil.copyfile(include, output / include.name)
    rtl = (*EARLIER, HERE / f"{TOP}.sv")
    tools = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--cc", "--exe", "--build", "--assert", "--Wall", "-Wno-PINCONNECTEMPTY",
                        "-j", "1", "--top-module", TOP, "--Mdir", output / "obj", *rtl, driver],
                       env=tools["verilator_environment"](tool), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    return output / "obj" / f"V{TOP}", {path.name: digest(path) for path in (*rtl, DRIVER, driver, include, Path(__file__))}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("native_au0", "stock_au0", "vectors", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    reference, capture, context, prior, previous_writers = (
        json.loads(path.read_text()) for path in (REFERENCE, CAPTURE, CONTEXT, PRIOR_SURFACE, PRIOR_WRITERS))
    expected_hash = reference["stock_and_instrumented_i420_sha256"]
    require(capture["source_sha256"] == reference["source_sha256"] and capture["stock_i420_sha256"] == expected_hash and
            all(run["reconstructed_i420_sha256"] == expected_hash for run in capture["observations"]) and
            all(path.stat().st_size == FRAME_BYTES and digest(path) == expected_hash for path in (args.native_au0, args.stock_au0)),
            "capture or independent stock I420 differs from original native AU0")
    require(digest(args.vectors) == context["native_vectors_sha256"], "native AU0 entropy/vector source changed")
    require(all(digest(path) == prior["sources_sha256"][path.name] for path in EARLIER) and
            digest(DRIVER) == previous_writers["source_sha256"][DRIVER.name], "previously sealed writer sources changed")

    args.output.mkdir(mode=0o700)
    modes = args.output / "au0-transform-modes.txt"
    prepare_modes(args.vectors, modes, capture, reference)
    model, sources = build(args.output, args.verilator)
    log = args.output / "replay.log"
    with log.open("xb") as output:
        run = subprocess.run([model, args.native_au0, args.stock_au0, modes], cwd=args.output,
                             stdout=output, stderr=subprocess.STDOUT, timeout=150)
    lines = log.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "eight-slice replay failed without a trace")
    scenarios = ("ready-after-reset", "stalled", "duplicate-terminal-band", "missing-positive-terminate", "ddr-error",
                 "epoch-invalidates-held-result", "stale-ddr-epoch", "ready-after-quarantine-reset")
    observations = {}
    for scenario, line in zip(scenarios, lines, strict=True):
        label, *fields = line.split()
        cycles, writes, peak, reorder, fourth, last_b, last_terminal, error = map(int, fields)
        require(label == scenario and cycles > max(last_b, last_terminal) and 0 < peak <= 64,
                "invalid publication timing or DDR credit count")
        expected = FRAME_BYTES // 32
        if label == "ddr-error":
            expected -= (17 * 24 * 3840 // 32) - fourth
        require(writes == expected and bool(error) == (label in ("duplicate-terminal-band", "missing-positive-terminate",
                                                               "ddr-error", "stale-ddr-epoch")),
                "invalid native writer retirement or frame error disposition")
        observations[label] = {"cycles_to_report": cycles, "writes": writes, "retired_b": writes, "peak_pending_b": peak,
                               "reordered_b": reorder, "fourth_slice_writes": fourth, "last_b_cycle": last_b,
                               "last_decoder_status_cycle": last_terminal, "report_error": bool(error),
                               "success_consumed": not error and label != "epoch-invalidates-held-result"}
        print(line)

    result = {"schema": "hawkeye-sony-au0-picture-surface-fence-v1", "physical": False,
              "joined_live_decoder": False, "input": "sealed RTL capture, original transform modes and terminal boundaries",
              "memory": "shared AXI write RTL and ordered-per-ID simulated DDR service",
              "native_au": 0, "native_pts": reference["native_pts"], "native_source_sha256": capture["source_sha256"],
              "reset_dropped_one_in_flight_b_with_external_quiescence_gate": True,
              "native_capture_sha256": digest(args.native_au0), "independent_stock_sha256": expected_hash,
              "native_slice_boundaries": [[item["first_mb"], item["actual_end_mb"]] for item in reference["slices"]],
              "frame_bytes": FRAME_BYTES, "native_vector_sha256": digest(args.vectors), "mode_sha256": digest(modes),
              "upstream_receipts_sha256": {path.name: digest(path) for path in (REFERENCE, CAPTURE, CONTEXT, PRIOR_SURFACE, PRIOR_WRITERS)},
              "sources_sha256": sources, "log_sha256": digest(log), "observations": observations}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
