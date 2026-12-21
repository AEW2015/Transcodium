#!/usr/bin/env python3
"""Stage the original LUMA8 level context bank and residual idle monitor."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
CHROMA = HERE.parent / "chroma_level_hot"
ENTROPY_SHA = "dc45c48449b55d38f15b14cf50755a40ad285d3e589fe3fd7980561a9ffe0a17"
sys.path.insert(0, str(CHROMA))
from stage_chroma_level_hot import ENTROPY, chroma_level_bank, chroma_level_monitor, pinned


def luma8_level_bank():
    source = chroma_level_bank().decode().replace("avc_sony_chroma_level_hot_context", "avc_sony_luma8_level_hot_context")
    source = source.replace("chroma DC and AC", "LUMA8 first and continuation")
    source = source.replace("DC_FIRST = 257, DC_LAST = 265, AC_FIRST = 266, AC_LAST = 275;",
                            "DC_FIRST = 426, DC_LAST = 430, AC_FIRST = 431, AC_LAST = 435;")
    source = source.replace("[8:0] dc_valid", "[4:0] dc_valid").replace("[9:0] ac_valid", "[4:0] ac_valid")
    source = source.replace("dc_contexts [9], ac_contexts [10]", "dc_contexts [5], ac_contexts [5]")
    source = source.replace("[3:0]", "[2:0]")
    for old, new in (("DC_FIRST", "FIRST_MIN"), ("DC_LAST", "FIRST_MAX"), ("AC_FIRST", "UNARY_MIN"), ("AC_LAST", "UNARY_MAX"),
                     ("dc_", "first_"), ("ac_", "unary_")):
        source = source.replace(old, new)
    return source.encode()


def luma8_level_monitor():
    source = chroma_level_monitor().decode()
    for old, new in (
        ("chroma_level_hot", "luma8_level_hot"), ("chroma-level-hot.log", "luma8-level-hot.log"), ("chroma level", "LUMA8 level"),
        ("[18:0] seen", "[9:0] seen"), ("5'(request_index", "4'(request_index"), ("9'd257", "9'd426"), ("9'd275", "9'd435"),
        (".hit(entropy.hot_chroma_level_hit)", ".hit(entropy.hot_luma8_level_hit)"),
        ("entropy.hot_chroma_hit)", "entropy.hot_chroma_hit || entropy.hot_chroma_level_hit)"),
        ("entropy.hot_chroma_level_value", "entropy.hot_luma8_level_value"),
    ):
        source = source.replace(old, new)
    return source.encode()


def overlay(original):
    entropy = pinned(original, ENTROPY_SHA)
    before = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit, hot_chroma_hit, hot_chroma_level_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value, hot_chroma_value, hot_chroma_level_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit || hot_chroma_hit || hot_chroma_level_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value | hot_chroma_value | hot_chroma_level_value;"""
    after = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit, hot_chroma_hit, hot_chroma_level_hit, hot_luma8_level_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value, hot_chroma_value, hot_chroma_level_value, hot_luma8_level_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit || hot_chroma_hit || hot_chroma_level_hit || hot_luma8_level_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value | hot_chroma_value | hot_chroma_level_value | hot_luma8_level_value;
    avc_sony_luma8_level_hot_context hot_luma8_level_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_luma8_level_hit), .read_context(hot_luma8_level_value)
    );"""
    if entropy.count(before) != 1:
        raise ValueError("expected one pinned level context fan-in")
    monitor = HERE / "au0_no_offer_monitor.sv"
    return {ENTROPY: entropy.replace(before, after).encode(), "avc_sony_luma8_level_hot_context.sv": luma8_level_bank(),
            "au0_luma8_level_hot_monitor.sv": luma8_level_monitor(), monitor.name: monitor.read_bytes()}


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
