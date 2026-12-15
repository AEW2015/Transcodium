"""Apply the fast single-tile syntax after the SU65P compact entropy overlay."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ASSETS = Path(os.getenv("SCU200_AV1_FIXED_ASSETS",
                        HERE.parents[4] / "work/av1-full-picture/xsim"))
Q80_SHA = "d90d3bb1a9ce24c51ab3131156917f5fc890e2c31e4bef8b8e312fcf971e692e"


def packed_cdf(bank):
    seed = (ASSETS / "fixed-cdfs.hex").read_bytes()
    if hashlib.sha256(seed).hexdigest() != Q80_SHA:
        raise ValueError("The fast entropy overlay requires the cam5 Q80 context defaults")
    words, addresses = [], []
    for addr, line in enumerate(seed.splitlines()):
        row = int(line, 16)
        if not row:
            continue
        addresses.append(f"10'd{addr}: base_of = 9'd{len(words)};")
        while row:
            if row & 0x80008000:
                raise ValueError(f"Expected 15-bit CDF in context {addr}")
            words.append(((row >> 16) & 32767) << 15 | (row & 32767))
            row >>= 32
    assert len(words) == 375
    values = [f"words[{i}] = 36'h{x:09x};" for i, x in enumerate(words)]
    interface = bank[:bank.index("    // Each compact context")]
    rtl = interface + (HERE / "cdf.sv").read_text()
    return rtl.replace("// @CONTEXTS@", "\n            ".join(addresses)).replace(
        "// @DEFAULTS@", "\n        ".join(values))


def apply(root):
    common = root.resolve(strict=True) / "rtl/common"
    bank = common / "av1_cdf_bank.sv"
    replacement = packed_cdf(bank.read_text())
    source = common / "av1_residual_tile.sv"
    config = "MODE_SYNTAX ? 1024 : 512"
    residual = source.read_text()
    if residual.count(config) != 1:
        raise ValueError("Stage compact Q80 entropy first")
    # Only visit initialized seeds. The token context address stays ten bits.
    residual = residual.replace("CDF_ADDR'(CDF_COUNT-1)", "CDF_ADDR'(374)")
    if "CDF_ADDR'(374)" not in residual:
        raise ValueError("Unexpected seed initialization sequence")
    args = ["patch", "--batch", "--forward", "--fuzz=0", "-p1", "-i", HERE / "tokens.patch"]
    subprocess.run(args + ["--dry-run"], cwd=common, check=True)
    subprocess.run(args, cwd=common, check=True)
    bank.write_text(replacement)
    source.write_text(residual)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    apply(parser.parse_args().root)
