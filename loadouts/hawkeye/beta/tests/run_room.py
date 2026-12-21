#!/usr/bin/env python3
"""Build and run the standalone V11d registered write-credit regression."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "fit", type=Path, help="staged V11d fit directory",
    )
    parser.add_argument("--seed", type=int, action="append", help="repeat for multiple seeds")
    args = parser.parse_args()
    source = args.fit.resolve()
    environment = os.environ.copy()
    with tempfile.TemporaryDirectory(prefix="room-build-") as build:
        command = [
            "verilator", "--binary", "--timing", "--assert", "-j", "2",
            "--top-module", "room_tb", "--Mdir", build,
            str(source / "rtl/support/hawkeye_mem_pkg.sv"),
            str(source / "prepared/emif/hawkeye_pr_read_buffer.sv"),
            str(source / "prepared/native_dma/hawkeye_dma_bank_arbiter.sv"),
            str(HERE / "room_tb.sv"),
        ]
        subprocess.run(command, check=True, env=environment, cwd=build)
        for seed in args.seed or (111, 127, 2026):
            subprocess.run([str(Path(build) / "Vroom_tb"), f"+seed={seed}"],
                           check=True, env=environment, cwd=build)


if __name__ == "__main__":
    main()
