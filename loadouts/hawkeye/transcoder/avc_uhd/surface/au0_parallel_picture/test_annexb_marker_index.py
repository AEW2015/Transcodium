#!/usr/bin/env python3
"""Measure exact per-word Annex B prefix indices on the original Sony AU0."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess


HERE = Path(__file__).resolve().parent
ADMISSION = HERE.parent / "au0_parallel_annexb/sony-au0-parallel-annexb-admission.json"
RTL = HERE / "avc_annexb_marker_index.sv"
BENCH = HERE / "annexb_marker_index_tb.cpp"
TOP = "avc_annexb_marker_index"


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def test(source, work, verilator):
    admission = json.loads(ADMISSION.read_bytes())
    original = digest(source)
    if original != admission["raw_annexb_sha256"]:
        raise ValueError("expected the exact original Sony AU0 Annex B stream")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                      if line.startswith("MemAvailable:")))
    if memory < 12 * 1024**2 or disk_usage(work.parent).free < 8 * 1024**3 + 64 * 1024**2:
        raise ValueError("insufficient RAM or disk for the marker index model")
    helpers = run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))
    tool = helpers["resolve_tool"](verilator)
    work.mkdir(mode=0o700)
    obj = work / "obj"
    with (work / "build.log").open("wb") as log:
        subprocess.run(["nice", "-n", "17", tool, "--cc", "--exe", "--build", "--assert", "-Wall", "-j", "1",
                        "--Mdir", obj, "--top-module", TOP, RTL, BENCH],
                       stdout=log, stderr=subprocess.STDOUT, env=helpers["verilator_environment"](tool),
                       timeout=90, check=True)
    logs = work / "replay.log"
    logs.write_bytes(subprocess.check_output([obj / f"V{TOP}", source], timeout=30))
    rows = {}
    fields = ("bytes", "accepted_words", "prefixes", "long_prefixes", "clocks", "peak_words", "held_clocks")
    for tag, row in zip(("original-ready", "original-stalled", "boundary-stalled"), logs.read_text().splitlines(), strict=True):
        label, *values = row.split()
        if label != tag:
            raise ValueError("unexpected marker replay result")
        rows[tag] = dict(zip(fields, map(int, values), strict=True))
    ready, stalled = rows["original-ready"], rows["original-stalled"]
    if (ready["clocks"] != ready["accepted_words"] + 2 or ready["prefixes"] != stalled["prefixes"] or
            ready["long_prefixes"] != stalled["long_prefixes"] or stalled["held_clocks"] == 0):
        raise ValueError("marker index did not preserve rate or exact stalls")
    report = {"scope": "Isolated 32-byte Annex B marker-index RTL simulation",
              "physical_hardware": False, "nal_payload_parsed": False, "original_annexb_sha256": original,
              "serial_admission_receipt_sha256": digest(ADMISSION),
              "source_sha256": {path.name: digest(path) for path in (RTL, BENCH, Path(__file__))},
              "replay_sha256": digest(logs), "observations": rows}
    (work / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for key in ("original", "output"):
        parser.add_argument(key, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    test(args.original, args.output, args.verilator)
