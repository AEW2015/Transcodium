#!/usr/bin/env python3
"""Run a candidate against the six-picture high-detail ProRes fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess


HERE = Path(__file__).resolve().parent
DONOR = HERE.parents[2] / "agilex5-hevc-av1"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="compiled Verilator replay variant")
    parser.add_argument("fixture", type=Path, help="codec worker's detail-full directory")
    parser.add_argument("output", type=Path, help="new evidence directory")
    parser.add_argument("--period-ps", default=10000, type=int)
    parser.add_argument("--verify-existing", action="store_true", help="validate a completed simulator invocation")
    args = parser.parse_args()
    build, fixture, output = (path.resolve() for path in (args.build, args.fixture, args.output))
    if not args.verify_existing:
        output.mkdir(parents=True)

    source = json.loads((fixture / "result.json").read_text())
    expected = fixture / "av1-reference/hardware.obu"
    cases = fixture / "cases.txt"
    surface = fixture / "scaled.nv12"
    if digest(expected) != source["av1_sha256"] or digest(surface) != source["scaled_nv12_sha256"]:
        raise ValueError("The high-detail byte or surface oracle changed")

    capture = output / "capture.obu"
    replay = runpy.run_path(str(HERE.parent / "codec/replay_prores.py"))
    trace_path = output / "trace.log"
    command_path = output / "command.json"
    arguments = [str(cases), str(expected), str(capture), "overlap", "5000", "300000"]
    if args.verify_existing:
        command = json.loads(command_path.read_text())
        binary = Path(command[0])
        if command[1:] != arguments or binary != (output / replay["TOP"]):
            raise ValueError("The saved simulation command does not match this replay")
        receipt = {"rtl_archive_sha256": digest(build / "obj" / (replay["TOP"] + "__ALL.a")),
                   "simulator_sha256": digest(binary), "harness_sha256": digest(output / "concurrent_tb.cpp"),
                   "host_harness_sha256": digest(output / "native_host.hpp")}
    else:
        binary, receipt = replay["link"](build, output, args.period_ps, False, credit_wrap=True,
                                         watchdog_ps=700_000_000_000)
        command = [str(binary), *arguments]
        command_path.write_text(json.dumps(command, indent=2) + "\n")
        with trace_path.open("w") as log, (output / "simulator-status.log").open("w") as status:
            subprocess.run(command, stdout=log, stderr=status, check=True, timeout=1800)

    lines = trace_path.read_text().splitlines(keepends=True)
    events = [line for line in lines if line.startswith(("camera_", "owners "))]
    if len(events) != len(lines):
        raw = output / "simulator-combined.log"
        if not raw.exists():
            raw.write_text("".join(lines))
        trace_path.write_text("".join(events))

    donor = runpy.run_path(str(DONOR / "work/prores/dual-packet-slot-next/replay.py"))
    control = source["runs"]["control"]["events"]
    control_fences = [control[f"camera_{index}"]["output_retire_ps"] for index in range(6)]
    control_gap_ms = max(right - left for left, right in zip(control_fences, control_fences[1:])) / 1e9
    reference = {
        "decoder_sha256": dict.fromkeys(("libdav1d", "libaom-av1"), source["av1_reconstruction_sha256"]),
        "worst_intervals_ms": {"native_release": control_gap_ms},
    }
    trace = donor["verify_run"](output, "high-detail", "overlap", expected.read_bytes(), reference, 300,
                                codec_period_ps=args.period_ps)
    trace.pop("archived_serial_worst_intervals_ms")
    trace["release_gap_improvement_vs_100mhz_control_ms"] = trace.pop("release_gap_improvement_over_archive_ms")
    trace.update(receipt, fixture_manifest_sha256=digest(fixture / "result.json"),
                 case_table_sha256=digest(cases), source_pts=source["source_pts"], time_base=source["time_base"],
                 scaled_nv12_sha256=source["scaled_nv12_sha256"], trace_sha256=digest(output / "trace.log"))
    (output / "result.json").write_text(json.dumps(trace, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    main()
