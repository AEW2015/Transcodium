#!/usr/bin/env python3
"""Exercise generation and memory error drain at the native predictor ports."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from replay_sony_p_cached_picture import BASE, CACHE_RTL, HERE, SEALED, WRAPPER, credits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("--predictor-sources", type=lambda value: Path(value).resolve(), default=credits.native.QPEL)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    sealed = json.loads(SEALED.read_text())
    predictor = tuple(args.predictor_sources / name for name in credits.native.PREDICTOR)
    BASE.require(all(BASE.digest(path) == sealed["compiled_sources_sha256"][path.name] for path in predictor),
                 "directed replay requires the exact native packed predictor")
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    environment = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = (*predictor, CACHE_RTL, WRAPPER, HERE / "cached_predictor_tb.cpp")
    with (args.work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", WRAPPER.stem,
                        "--Mdir", args.work / "obj", *sources], stdout=log, stderr=subprocess.STDOUT,
                       env=environment(verilator), check=True, timeout=180)
    result = subprocess.check_output([args.work / "obj" / f"V{WRAPPER.stem}"], text=True, timeout=30)
    (args.work / "ports.log").write_text(result)
    exact, reads, returned, peak, held, address_stalls, response_waits, behind_error = map(int, result.split())
    BASE.require(exact == 1536 and reads == returned and 2 <= peak <= 4 and min(
        held, address_stalls, response_waits, behind_error) > 0, "incomplete error drain or generation coverage")
    receipt = {"schema": "hawkeye-p-native-cached-predictor-ports-v1", "result": "PASS",
               "checked": ["reuse same generation", "reject stale generation", "reload same address after generation change",
                           "defer new generation until active prediction retires", "drain reads after Bank A error",
                           "retry successfully after a failed read"],
               "exact_prediction_samples": exact, "physical_reads_accepted": reads, "physical_reads_retired": returned,
               "max_outstanding_reads": peak, "reference_transition_stall_cycles": held,
               "stalled_bank_command_cycles": address_stalls, "bank_return_delay_cycles": response_waits,
               "other_reads_pending_on_error": behind_error,
               "source_sha256": {path.name: BASE.digest(path) for path in (*sources, Path(__file__))}}
    destination = args.work / "sony-native-p-cached-predictor-ports.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
