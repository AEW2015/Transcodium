"""Overlay the high-throughput entropy engine on a private SU65P real-time tree."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent


def replace(text, original, new):
    if text.count(original) != 1:
        raise ValueError(f"Unexpected staged entropy source at {original!r}")
    return text.replace(original, new)


def apply(root):
    common = root.resolve(strict=True) / "rtl/common"
    tile = common / "av1_fixed_tile.sv"
    tokens = common / "av1_dct_coeff_tokens.sv"
    entropy = common / "av1_residual_tile.sv"
    rtl = entropy.read_text()
    if "CDF_ADDR'(374)" not in rtl or "wire single_column =" not in tokens.read_text():
        raise ValueError("Stage the SU65P real-time profile before this overlay")
    fixed = replace(tile.read_text(), ".N(16), .REUSE_BASE_SIGN_RECORD(0)", ".N(16)")
    first = rtl.index("    assign start_ready =")
    end = rtl.index("    av1_adaptive_tile #", first)
    rtl = rtl[:first] + (HERE / "fifo.svh").read_text() + "\n" + rtl[end:]
    first = rtl.index("        .in_valid((token_valid || using_mode)")
    end = rtl.index("        .finish_ready(lane_finish_ready)", first)
    rtl = rtl[:first] + """        .in_valid(issue), .in_ready(lane_ready),
        .in_address(command[18:9]), .in_symbol(command[8:5]),
        .in_max_symbol(command[4:1]), .adapt(command[0]),
        .finish(finish && enabled && empty && !offer),
""" + rtl[end:]
    tokens.write_text((HERE / "tokens.sv").read_text())
    tile.write_text(fixed)
    entropy.write_text(rtl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    apply(parser.parse_args().root)
