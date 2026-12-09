#!/usr/bin/env python3
"""Drive the capture-matched Sony AU0 VCL1 block stream through the real I420 writer."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
SURFACE = HERE.parent
AVC = SURFACE.parent
NATIVE = AVC / "syntax/native_picture"
CAPTURE = NATIVE / "live_pps/sony-au0-first-vcl-live-pps.json"
META = NATIVE / "context_handoff/sony-au0-context-handoff.json"
ORACLE = NATIVE / "sony-native-i-picture-reproduction.json"
CONTROL = SURFACE / "sony-i420-slice-writers.json"
TOP = "avc_uhd_au0_surface"
RESULT = "sony-au0-vcl1-surface-publication.json"
STRIP_MBS = 3840
STRIP_BYTES = 3840 * 256 * 3 // 2


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def prepare_modes(source, path):
    with source.open() as vectors:
        header = vectors.readline().split()
        require(header[:2] == ["0", "0"] and int(header[-1]) == STRIP_MBS, "sealed vector prefix is not native AU0 VCL1")
        modes = [int(vectors.readline().split()[0]) for _ in range(STRIP_MBS)]
    require(set(modes) == {0, 1} and modes.count(1) == 332, "original VCL1 does not have the sealed transform mix")
    path.write_text(" ".join(map(str, modes)) + "\n")
    return len(modes) * 24 - sum(modes) * 12


def stage_driver(source):
    text = source.read_text().replace("Vavc_uhd_i420_store", f"V{TOP}")
    first = text.index("void drive_chunk(")
    sink = text.index("struct AxiSink", first)
    after_sink = text.index("void launch(", sink)
    return text[:first] + text[sink:after_sink] + '#include "au0_surface_replay.inc"\n'


def build(args, control):
    writer = SURFACE / "avc_uhd_i420_store.sv"
    prior = SURFACE / "i420_store_tb.cpp"
    for path in (writer, prior):
        require(digest(path) == control["source_sha256"][path.name], f"sealed writer source changed at {path.name}")
    driver = args.output / f"{TOP}.cpp"
    driver.write_text(stage_driver(prior))
    include = args.output / "au0_surface_replay.inc"
    shutil.copyfile(HERE / include.name, include)
    files = (writer, HERE / "avc_uhd_i420_chunk_adapter.sv", HERE / f"{TOP}.sv", driver)
    tools = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = tools["resolve_tool"](args.verilator)
    with (args.output / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--assert", "--Wall", "-j", "1", "--top-module", TOP,
                        "--Mdir", args.output / "obj", *files],
                       env=tools["verilator_environment"](verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=160)
    return args.output / "obj" / f"V{TOP}", {path.name: digest(path) for path in (*files, include, prior)}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("live_pps_strip", "stock_au0", "native_vectors", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    sealed, reference, source, control = (json.loads(p.read_text()) for p in (CAPTURE, ORACLE, META, CONTROL))
    capture = next(o for o in sealed["observations"] if o["scenario"] == "complete" and o["gap_cycles"] == 3)
    require(digest(args.live_pps_strip) == capture["stock_i420_strip_sha256"] and
            digest(args.stock_au0) == reference["stock_i420_sha256"] and
            digest(args.native_vectors) == source["native_vectors_sha256"], "original VCL1 capture or source oracle changed")
    args.output.mkdir(mode=0o700)
    modes = args.output / "vcl1-transform-modes.txt"
    total_blocks = prepare_modes(args.native_vectors, modes)
    model, compiled = build(args, control["preserved_single_writer_control"])
    log = args.output / "test.log"
    with log.open("xb") as output:
        run = subprocess.run([model, args.live_pps_strip, args.stock_au0, modes], stdout=output, stderr=subprocess.STDOUT,
                             cwd=args.output, timeout=120)
    lines = log.read_text().splitlines()
    require(run.returncode == 0, lines[-1] if lines else "AU0 sample-to-surface replay failed without a trace")
    expected = ("ready", "stalled", "duplicate-block", "early-decode-error", "late-decode-error",
                "ddr-error", "same-instance-retry")
    observations = {}
    for label, line in zip(expected, lines, strict=True):
        name, *data = line.split()
        cycles, raw_blocks, writes, replies, peak, wait, input_stalls, error = map(int, data)
        require(name == label and writes == replies and 0 <= peak <= 8, "surface credits or scenario differ")
        if label in ("ready", "stalled", "late-decode-error", "same-instance-retry"):
            require(raw_blocks == total_blocks and writes == STRIP_BYTES // 32, "full VCL1 write count differs")
        if label in ("stalled", "late-decode-error"):
            require(wait >= 37 and input_stalls > 0, "stalled admission or final decoder status was not exercised")
        require(bool(error) == (label in ("duplicate-block", "early-decode-error", "late-decode-error", "ddr-error")),
                "incomplete original slice was published incorrectly")
        observations[label] = {"cycles": cycles, "accepted_pixel_blocks": raw_blocks, "matched_aligned_writes": writes,
                               "retired_responses": replies, "peak_pending_responses": peak,
                               "cycles_waiting_for_decoder_after_writer_report": wait,
                               "stalled_raw_input_cycles": input_stalls, "publication_error": bool(error)}
        print(line, flush=True)
    result = {"schema": "hawkeye-sony-au0-vcl1-surface-publication-v1", "physical": False, "native_au": 0,
              "native_vcl": 1, "fixture_replays_captured_decoder_blocks": True, "joined_live_decoder": False,
              "prior_live_pps_receipt_sha256": digest(CAPTURE), "prior_writer_receipt_sha256": digest(CONTROL),
              "input_strip_sha256": digest(args.live_pps_strip), "stock_au0_sha256": digest(args.stock_au0),
              "transform_mode_sha256": digest(modes), "intra16_macroblocks": 3508, "intra8_macroblocks": 332,
              "slice_bytes_written": STRIP_BYTES, "test_log_sha256": digest(log), "sources_sha256": compiled,
              "observations": observations}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
