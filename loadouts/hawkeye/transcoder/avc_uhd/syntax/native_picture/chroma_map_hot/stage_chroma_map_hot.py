#!/usr/bin/env python3
"""Stage an isolated mirror for the original chroma DC/AC SIG and LAST contexts."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
LUMA8 = HERE.parent / "luma8_map_hot"
ENTROPY_SHA = "ea96393bfdcc02eba55f1cfab0cff4022515542e72b62f23fb2cc3a6b7f9336e"
sys.path.insert(0, str(LUMA8))
from stage_luma8_map_hot import ENTROPY, mirror_source, monitor_source, pinned


def chroma_monitor():
    source = monitor_source().decode()
    for old, new in (
        ("luma8_map_hot", "chroma_map_hot"), ("luma8-map-hot.log", "chroma-map-hot.log"),
        ("LUMA8", "chroma"), ("[23:0] seen", "[33:0] seen"),
        ("request_index >= 9'd402 && request_index <= 9'd425",
         "(request_index >= 9'd149 && request_index <= 9'd165) ||\n"
         "                       (request_index >= 9'd210 && request_index <= 9'd226)"),
        ("5'(request_index - 9'd402)", "request_index <= 9'd165 ? 6'(request_index - 9'd149) : 6'(request_index - 9'd210) + 6'd17"),
        (".other_hit(entropy.hot_map_hit || entropy.hot_level_hit)",
         ".other_hit(entropy.hot_map_hit || entropy.hot_level_hit || entropy.hot_luma8_hit)"),
        ("entropy.hot_luma8_value", "entropy.hot_chroma_value"),
        (".hit(entropy.hot_luma8_hit)", ".hit(entropy.hot_chroma_hit)"),
    ):
        source = source.replace(old, new)
    return source.encode()


def overlay(original):
    entropy = pinned(original, ENTROPY_SHA)
    before = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value;"""
    after = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit, hot_chroma_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value, hot_chroma_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit || hot_chroma_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value | hot_chroma_value;
    avc_sony_chroma_map_hot_context hot_chroma_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_chroma_hit), .read_context(hot_chroma_value)
    );"""
    if entropy.count(before) != 1:
        raise ValueError("expected one pinned local context fan-in")
    name = "avc_sony_chroma_map_hot_context"
    return {ENTROPY: entropy.replace(before, after).encode(),
            f"{name}.sv": mirror_source(name, "chroma", (149, 165), (210, 226)),
            "au0_chroma_map_hot_monitor.sv": chroma_monitor()}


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
