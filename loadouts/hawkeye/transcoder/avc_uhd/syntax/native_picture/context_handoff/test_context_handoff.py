#!/usr/bin/env python3
"""Check warm residual command timing and registered stall or cold behavior."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from replay_context_handoff import BRIDGE, CONTROL, HERE, profile, row
from stage_context_handoff import bridge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    original = HERE.parents[1] / "native_first" / BRIDGE
    sealed = json.loads(CONTROL.read_text())["compiled_rtl_sha256"][BRIDGE]
    row.require(row.digest(original) == sealed, "expected the sealed prior residual bridge")
    args.work.mkdir(mode=0o700, parents=True)
    candidate = args.work / BRIDGE
    candidate.write_text(bridge(original.read_text()))
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    env = runpy.run_path(str(profile.native.live.AVC.parents[1] /
                               "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    bench = HERE / "context_handoff_tb.sv"
    with (args.work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--binary", "--timing", "--Wall", "-j", "1", "--top-module", bench.stem,
                        "--Mdir", args.work / "obj", candidate, bench],
                       stdout=output, stderr=subprocess.STDOUT, env=env(verilator), check=True, timeout=180)
    log = subprocess.check_output([args.work / "obj" / f"V{bench.stem}"], text=True, timeout=20)
    (args.work / "context-handoff.log").write_text(log)
    line, = [line for line in log.splitlines() if line.startswith("CONTEXT_HANDOFF_PASS ")]
    names = ("immediate_warm_commands", "warm_commands_preserved_while_stalled", "cold_registered_commands",
             "exact_context_commits", "rejected_context_commits", "reset_dropped_pending_command")
    counters = tuple(map(int, line.split()[1:]))
    row.require(counters == (2, 1, 1, 2, 2, 1), "incomplete directed residual context coverage")
    receipt = {"schema": "hawkeye-sony-au0-context-handoff-ports-v1", "result": "PASS",
               "tested": dict(zip(names, counters, strict=True)), "original_bridge_sha256": sealed,
               "candidate_bridge_sha256": row.digest(candidate),
               "sources_sha256": {path.name: row.digest(path) for path in
                                  (bench, HERE / "stage_context_handoff.py", Path(__file__))}}
    destination = args.work / "sony-au0-context-handoff-ports.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
