#!/usr/bin/env python3
"""Replay the independent CABAC arithmetic corpus against the bypass candidate."""

import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

from profile_sony_au0 import DECODER, HERE, SEALED, native, row
from stage_fast_bypass import bypass

sys.path.insert(0, str(row.CABAC))
from test_cabac import Trace, directed, randomized


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    original = row.CABAC / DECODER
    original_hash = json.loads(SEALED.read_text())["rtl_sources_sha256"][DECODER]
    row.require(row.digest(original) == original_hash, "expected the sealed native arithmetic decoder")
    candidate = args.work / DECODER
    candidate.write_text(bypass(original.read_text()))

    trace = Trace()
    directed(trace)
    randomized(trace, seed=746461)
    vectors = args.work / "arithmetic-vectors.txt"
    trace.write(vectors)
    bench = row.CABAC / "avc_cabac_bin_decoder_tb.cpp"
    model = candidate.stem
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = runpy.run_path(str(native.live.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (args.work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "-Wall", "-j", "1", "--top-module", model,
                        "--Mdir", args.work / "obj", f"-I{row.CABAC}", candidate, bench], stdout=output,
                       stderr=subprocess.STDOUT, env=environment(verilator), check=True, timeout=180)
    executable = args.work / "obj" / f"V{model}"
    observations = []
    for seed in ("0", "11965", "49257"):
        output = subprocess.check_output([executable, vectors, seed], text=True, timeout=120).strip()
        values = dict((key, int(value)) for key, value in re.findall(r"(\w+)=(\d+)", output))
        row.require(values["seed"] == int(seed) and values["simultaneous"] > 0 and
                    (not int(seed) or min(values["input_stalls"], values["response_stalls"]) > 0),
                    "arithmetic replay did not exercise full ready/valid backpressure")
        observations.append(values)
        print(output, flush=True)
    outcome = {"schema": "hawkeye-cabac-bypass-candidate-standalone-v1", "result": "PASS",
               "arithmetic_commands_per_schedule": sum(event[0] == "C" for event in trace.events),
               "initializations_per_schedule": sum(event[0] == "S" for event in trace.events),
               "input_vector_sha256": row.digest(vectors), "original_cabac_sha256": original_hash,
               "candidate_cabac_sha256": row.digest(candidate), "observations": observations,
               "sources_sha256": {path.name: row.digest(path) for path in
                                  (bench, row.CABAC / "test_cabac.py", Path(__file__), HERE / "stage_fast_bypass.py")}}
    destination = args.work / "sony-au0-fast-bypass-arithmetic.json"
    destination.write_text(json.dumps(outcome, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
