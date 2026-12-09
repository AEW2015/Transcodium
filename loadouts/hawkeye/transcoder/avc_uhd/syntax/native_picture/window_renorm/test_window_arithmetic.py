#!/usr/bin/env python3
"""Check staged and fused nine-bit CABAC arithmetic against the independent corpus."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess
import sys

from stage_window_test import corpus_driver


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
CABAC = AVC / "cabac"
TOP = "avc_cabac_window_tb"
RESULT = "sony-au0-window-arithmetic.json"
sys.path.insert(0, str(CABAC))
from test_cabac import Trace, directed, randomized


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    checker = CABAC / "avc_cabac_bin_decoder_tb.cpp"
    bench = args.output / f"{TOP}.cpp"
    bench.write_text(corpus_driver(checker.read_text()))
    shutil.copyfile(HERE / "window_eos_cases.inc", args.output / "window_eos_cases.inc")
    sources = tuple(HERE / name for name in ("avc_cabac_bin_decoder_window.sv", "avc_cabac_window_reservoir.sv", f"{TOP}.sv"))
    trace = Trace()
    directed(trace)
    randomized(trace, seed=746461)
    vectors = args.output / "arithmetic-vectors.txt"
    trace.write(vectors)
    environment = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = environment["resolve_tool"](args.verilator)
    env = environment["verilator_environment"](verilator)
    observations = {}
    for mode, fuse in (("staged", 0), ("fused", 1)):
        obj = args.output / mode
        with (args.output / f"{mode}-build.log").open("xb") as log:
            subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", TOP,
                            f"-GFUSE_COMMAND=1'b{fuse}", "--Mdir", obj, f"-I{CABAC}", *sources, bench],
                           env=env, stdout=log, stderr=subprocess.STDOUT, timeout=120, check=True)
        observations[mode] = []
        for seed in (0, 11965, 49257):
            text = subprocess.check_output([obj / f"V{TOP}", vectors, str(seed)], text=True, timeout=90)
            values = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", text)}
            if (values["simultaneous"] == 0 or values["directed_partial_initialization"] != 1 or
                    values["directed_partial_renormalization"] != 1):
                raise ValueError("window corpus did not cover stalls, truncated arithmetic and same-cycle turnover")
            print(mode, " ".join(text.splitlines()), flush=True)
            observations[mode].append(values)
    result = {"schema": "hawkeye-avc-cabac-bounded-window-arithmetic-v1", "physical": False,
              "window_bits": 9, "fifo_bits": 24, "max_refill_bits": 8,
              "arithmetic_commands_per_schedule": sum(event[0] == "C" for event in trace.events),
              "initializations_per_schedule": sum(event[0] == "S" for event in trace.events),
              "input_vector_sha256": digest(vectors), "results": observations,
              "sources_sha256": {path.name: digest(path) for path in (*sources, checker, bench, CABAC / "test_cabac.py",
                                                                   HERE / "window_eos_cases.inc", HERE / "stage_window_test.py")}}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
