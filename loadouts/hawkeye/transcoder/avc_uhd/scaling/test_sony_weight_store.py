#!/usr/bin/env python3
"""Check shadow publication and readback of both original Sony PPS matrices."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from hashlib import sha256

from verify_scaling_lists import expected_from_trace


HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ffmpeg_trace", type=Path, help="trace_headers output from the original Sony MP4")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--iverilog-base", type=Path)
    parser.add_argument("--vvp", default="vvp")
    args = parser.parse_args()
    original = expected_from_trace(args.ffmpeg_trace)
    receipt = json.loads((HERE / "result.json").read_text())["pps"]
    with TemporaryDirectory(prefix="hawkeye-avc-weight-store-") as temporary:
        work = Path(temporary)
        vectors, binary = work / "weights.hex", work / "test.vvp"
        with vectors.open("w") as output:
            for pps in (2, 3):
                _, _, rows = original[pps]
                raster = bytes(weight for _, _, _, weight in sorted(rows, key=lambda entry: (entry[0], entry[2])))
                if len(raster) != 224 or sha256(raster).hexdigest() != receipt[str(pps)]["raster_sha256"]:
                    raise ValueError(f"weights for PPS {pps} differ from the original comparison")
                for matrix, _, index, weight in rows:
                    output.write(f"{matrix << 14 | index << 8 | weight:05x}\n")
        base = ["-B", args.iverilog_base] if args.iverilog_base else []
        subprocess.run([args.iverilog, *base, "-g2012", "-s", "avc_sony_weight_store_tb", "-o", binary,
                        HERE / "avc_sony_weight_store.sv", HERE / "avc_sony_weight_store_tb.sv"], check=True)
        subprocess.run([args.vvp, binary, f"+VECTORS={vectors}"], check=True)


if __name__ == "__main__":
    main()
