"""Build the HEVC reference reader and compare its AXI trace with the archived run."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
TOP = "hevc_p_reference_window_axi"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hevc-reference-") as build:
        subprocess.run([args.verilator, "--cc", "--exe", "--build", "--assert", "--top-module", TOP,
                        "--Mdir", build, "-GWIDTH=3840", "-GHEIGHT=2160", "-GAXI_ID=7'd5",
                        "-GCACHE_LINES=16", "-GWIDE_INTEGER=1'b1", "-CFLAGS", "-DCACHE_LINES=16 -std=c++17",
                        str(HERE / f"{TOP}.sv"), str(HERE / "p_reference_window_axi_tb.cpp")], check=True)
        trace = subprocess.check_output([str(Path(build) / f"V{TOP}")], text=True)
    measured = dict(word.split("=") for word in trace.split())
    expected = json.loads((HERE / "comparison.json").read_text())["forward"]
    for name, value in expected.items():
        if name != "rtl_sha256" and int(measured[name]) != value:
            raise ValueError(f"{name}: expected {value}, got {measured[name]}")
    print(trace.strip())


if __name__ == "__main__":
    main()
