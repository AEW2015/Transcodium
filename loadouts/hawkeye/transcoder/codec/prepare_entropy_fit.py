#!/usr/bin/env python3
"""Prepare matched standalone entropy targets for Arria 10."""

import argparse
import json
from pathlib import Path
from shutil import copyfile

from replay_prores import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--donor", type=Path, required=True)
    args = parser.parse_args()
    trial = args.donor.resolve() / "work/prores/entropy-prefix-trial"
    base = trial / "timing/control"
    filenames = [f"entropy_timing.{suffix}" for suffix in ("qpf", "qsf", "sdc", "sv")]
    args.out.mkdir(parents=True)
    for name, decoder in (("control", base / "prores_coefficients.sv"),
                          ("paired", trial / "rtl/prores_coefficients_paired.sv")):
        out = args.out / name
        out.mkdir()
        inputs = {file: base / file for file in filenames}
        inputs["prores_coefficients.sv"] = decoder
        for filename, path in inputs.items():
            copyfile(path, out / filename)
        (out / "sources.json").write_text(json.dumps({file: digest(path) for file, path in inputs.items()}, indent=2) + "\n")


if __name__ == "__main__":
    main()
