#!/usr/bin/env python3
"""Add only the local I16 level mirror to the sealed SIGN-to-FIRST top."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
ENTROPY = "avc_i_row_cross_entropy.sv"
ENTROPY_PIN = "18c8a06a1d1976c3f5f4d4b0812cc2b9d0af26e713d94c47f0565f2db191ec37"
MIRROR = HERE / "avc_sony_i16_level_hot_context.sv"


def overlay(original):
    if sha256(original).hexdigest() != ENTROPY_PIN:
        raise ValueError("level-hot context changes require the exact SIGN-to-FIRST entropy top")
    before = b"""    logic hot_hit;
    logic [6:0] hot_context;
    avc_sony_i16_map_hot_context hot_map_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_hit), .read_context(hot_context)
    );"""
    after = b"""    logic hot_hit, hot_map_hit, hot_level_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value;
    assign hot_hit = hot_map_hit || hot_level_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value;
    avc_sony_i16_map_hot_context hot_map_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_map_hit), .read_context(hot_map_value)
    );
    avc_sony_i16_level_hot_context hot_level_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_level_hit), .read_context(hot_level_value)
    );"""
    if original.count(before) != 1:
        raise ValueError("expected one pinned hot map context instance")
    return {ENTROPY: original.replace(before, after), MIRROR.name: MIRROR.read_bytes()}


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
