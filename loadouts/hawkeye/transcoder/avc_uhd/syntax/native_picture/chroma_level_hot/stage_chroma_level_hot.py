#!/usr/bin/env python3
"""Stage a local mirror for the original chroma DC and AC level contexts."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
LEVEL = HERE.parent / "level_hot"
MAP = HERE.parent / "luma8_map_hot"
ENTROPY_SHA = "f3d95cb1b08ee667b17aa405388b98e7343bcaac2cde1d6b1d336aad5d0a9389"
BANK_SHA = "73676fae22dd6db15c117b2b0f9be898f06b5ec38306217b2ea21edbabeae24b"
sys.path.insert(0, str(MAP))
from stage_luma8_map_hot import ENTROPY, MONITOR, MONITOR_SHA, pinned


def chroma_level_bank():
    source = pinned((LEVEL / "avc_sony_i16_level_hot_context.sv").read_bytes(), BANK_SHA)
    source = source.replace("I16 luma DC and AC", "chroma DC and AC")
    source = source.replace("avc_sony_i16_level_hot_context", "avc_sony_chroma_level_hot_context")
    source = source.replace("DC_FIRST = 227, DC_LAST = 236, AC_FIRST = 237, AC_LAST = 246;",
                            "DC_FIRST = 257, DC_LAST = 265, AC_FIRST = 266, AC_LAST = 275;")
    source = source.replace("logic [9:0] dc_valid, ac_valid;", "logic [8:0] dc_valid;\n    logic [9:0] ac_valid;")
    return source.replace("dc_contexts [10], ac_contexts [10]", "dc_contexts [9], ac_contexts [10]").encode()


def chroma_level_monitor():
    source = pinned(MONITOR.read_bytes(), MONITOR_SHA)
    for old, new in (
        ("au0_level_hot_monitor", "au0_chroma_level_hot_monitor"),
        ("level_hot_monitor_inst", "chroma_level_hot_monitor_inst"), ("level-hot.log", "chroma-level-hot.log"),
        ("I16 level", "chroma level"), ("I16 mirror", "chroma level mirror"), ("[19:0] seen", "[18:0] seen"),
        ("9'd227", "9'd257"), ("9'd246", "9'd275"), ("logic hit, map_hit, initialized", "logic hit, other_hit, initialized"),
        ("if (map_hit ||", "if (other_hit ||"), ("entropy.hot_level_value", "entropy.hot_chroma_level_value"),
        (".hit(entropy.hot_level_hit), .map_hit(entropy.hot_map_hit)",
         ".hit(entropy.hot_chroma_level_hit),\n"
         "    .other_hit(entropy.hot_map_hit || entropy.hot_level_hit || entropy.hot_luma8_hit || entropy.hot_chroma_hit)"),
    ):
        source = source.replace(old, new)
    return source.encode()


def overlay(original):
    entropy = pinned(original, ENTROPY_SHA)
    before = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit, hot_chroma_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value, hot_chroma_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit || hot_chroma_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value | hot_chroma_value;"""
    after = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit, hot_chroma_hit, hot_chroma_level_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value, hot_chroma_value, hot_chroma_level_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit || hot_chroma_hit || hot_chroma_level_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value | hot_chroma_value | hot_chroma_level_value;
    avc_sony_chroma_level_hot_context hot_chroma_level_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_chroma_level_hit), .read_context(hot_chroma_level_value)
    );"""
    if entropy.count(before) != 1:
        raise ValueError("expected one pinned chroma context fan-in")
    return {ENTROPY: entropy.replace(before, after).encode(),
            "avc_sony_chroma_level_hot_context.sv": chroma_level_bank(),
            "au0_chroma_level_hot_monitor.sv": chroma_level_monitor()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("entropy", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = overlay(args.entropy.read_bytes())
    args.output.mkdir(mode=0o700)
    for name, body in sources.items():
        (args.output / name).write_bytes(body)
        print(name, sha256(body).hexdigest())


if __name__ == "__main__":
    main()
