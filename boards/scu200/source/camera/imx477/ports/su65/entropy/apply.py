"""Stage the single-column Q80 SU65P entropy overlay in an isolated candidate."""
import argparse
import hashlib
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = Path(os.getenv("SCU200_AV1_FIXED_ASSETS",
                        HERE.parents[4] / "work/av1-full-picture/xsim"))
Q80_SHA = "d90d3bb1a9ce24c51ab3131156917f5fc890e2c31e4bef8b8e312fcf971e692e"


def sub(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"Unexpected RTL around {before!r}")
    return source.replace(before, after)


def compact_cdf(bank):
    seed = (ASSETS / "fixed-cdfs.hex").read_bytes()
    if hashlib.sha256(seed).hexdigest() != Q80_SHA:
        raise ValueError("This overlay requires the cam5 Q80 context defaults")
    # Discard unused contexts and the implicit zero at the end of each CDF.
    words, addresses = [], []
    for addr, line in enumerate(seed.splitlines()):
        row = int(line, 16)
        if not row:
            continue
        addresses.append(f"10'd{addr}: base_of = 10'd{len(words)};")
        words.append(0)
        while row:
            words.append(row & 65535)
            row >>= 16
    assert len(words) == 762
    values = [f"words[{i}] = 16'h{x:04x};" for i, x in enumerate(words)]
    interface = bank[:bank.index("    logic [261:0] contexts")]
    rtl = interface + (HERE / "cdf.sv").read_text()
    rtl = sub(rtl, "// @CONTEXTS@", "\n            ".join(addresses))
    return sub(rtl, "// @DEFAULTS@", "\n        ".join(values))


def apply(root):
    common = root.resolve(strict=True) / "rtl/common"
    bank = common / "av1_cdf_bank.sv"
    replacement = compact_cdf(bank.read_text())
    args = ["patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", HERE / "tokens.patch"]
    subprocess.run(args + ["--dry-run"], cwd=common, check=True)
    subprocess.run(args, cwd=common, check=True)
    bank.write_text(replacement)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    apply(parser.parse_args().root)
