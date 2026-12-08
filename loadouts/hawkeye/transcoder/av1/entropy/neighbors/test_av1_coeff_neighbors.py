#!/usr/bin/env python3
"""Check the tile neighbor RTL against independent full coefficient grids."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
TOP = "av1_coeff_neighbors"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new test output directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = runpy.run_path(str(HERE.parents[3] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    sources = [HERE / f"{TOP}.sv", HERE / f"{TOP}_tb.cpp"]
    with (work / "build.log").open("wb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "2", "--top-module", TOP,
                        "--Mdir", work / "obj", *sources], env=environment(verilator), stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=120)
    run = subprocess.check_output([work / "obj" / f"V{TOP}"], text=True, timeout=30)
    blocks, faults, cropped_sign_overrides, *contexts = map(int, run.split())
    if (blocks, faults, len(contexts)) != (9180, 4, 6) or cropped_sign_overrides < 1:
        raise ValueError("incomplete tile neighbor coverage")
    report = {"scope": "Fixed AV1 tile coefficient context state against causal full-grid reference",
              "physical_hardware": False, "plane_block_geometry": [30, 34], "tiles": 3,
              "matched_block_contexts": blocks, "rejected_malformed_sequences": faults,
              "cropped_bottom_opposite_sign_contexts": cropped_sign_overrides,
              "chroma_skip_context_counts_7_to_9": contexts[:3], "dc_sign_context_counts_0_to_2": contexts[3:],
              "compiled_sources_sha256": {s.name: sha256(s.read_bytes()).hexdigest() for s in sources}}
    path = work / "coeff-neighbors-result.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
