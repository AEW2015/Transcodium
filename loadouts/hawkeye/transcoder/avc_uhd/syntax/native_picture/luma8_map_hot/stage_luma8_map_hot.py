#!/usr/bin/env python3
"""Stage an isolated LUMA8 SIG/LAST mirror using the proven I16 map bank."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
ENTROPY = "avc_i_row_cross_entropy.sv"
ENTROPY_SHA = "e759609b1c851f86e40cbc8dddc13c530f1de39e7bf3b1f8423e26e2cc6c12f9"
MAP = HERE.parent / "map_hot_context/avc_sony_i16_map_hot_context.sv"
MAP_SHA = "cfbd514ec21eb2efb1fd8486e9e65043462c83de7877476b9b80cc2e5ee63119"
MONITOR = HERE.parent / "level_hot/au0_level_hot_monitor.sv"
MONITOR_SHA = "7d5cea86c9d85c0f9db70eae53132dbc850e7e3a33e918fcdd1ed2f1f8a8822e"


def pinned(body, expected):
    if sha256(body).hexdigest() != expected:
        raise ValueError("LUMA8 hot mirror requires the sealed maps, monitors and entropy source")
    return body.decode()


def mirror_source(name, label, sig, last):
    sig_count = sig[1] - sig[0] + 1
    last_count = last[1] - last[0] + 1
    index_msb = (max(sig_count, last_count) - 1).bit_length() - 1
    source = pinned(MAP.read_bytes(), MAP_SHA).replace("avc_sony_i16_map_hot_context", name)
    source = source.replace("two progressive I16 map", f"two progressive {label} map")
    source = source.replace("SIG_FIRST = 105, SIG_LAST = 133, LAST_FIRST = 166, LAST_LAST = 194;",
                            f"SIG_FIRST = {sig[0]}, SIG_LAST = {sig[1]}, LAST_FIRST = {last[0]}, LAST_LAST = {last[1]};")
    source = source.replace("logic [28:0] sig_valid, last_valid;",
                            f"logic [{sig_count - 1}:0] sig_valid;\n    logic [{last_count - 1}:0] last_valid;")
    source = source.replace("significant_contexts [29], last_contexts [29];",
                            f"significant_contexts [{sig_count}], last_contexts [{last_count}];")
    return source.replace("[4:0]", f"[{index_msb}:0]").encode()


def monitor_source():
    source = pinned(MONITOR.read_bytes(), MONITOR_SHA).replace("au0_level_hot_monitor", "au0_luma8_map_hot_monitor")
    for old, new in (
        ("level_hot_monitor_inst", "luma8_map_hot_monitor_inst"), ("level-hot.log", "luma8-map-hot.log"),
        ("I16 level", "LUMA8 map"), ("I16 mirror", "LUMA8 mirror"), ("level_context", "map_context"), ("[19:0] seen", "[23:0] seen"),
        ("9'd227", "9'd402"), ("9'd246", "9'd425"), ("logic hit, map_hit, initialized", "logic hit, other_hit, initialized"),
        ("if (map_hit ||", "if (other_hit ||"), ("entropy.hot_level_value", "entropy.hot_luma8_value"),
        (".hit(entropy.hot_level_hit), .map_hit(entropy.hot_map_hit)",
         ".hit(entropy.hot_luma8_hit), .other_hit(entropy.hot_map_hit || entropy.hot_level_hit)"),
    ):
        source = source.replace(old, new)
    return source.encode()


def overlay(original):
    entropy = pinned(original, ENTROPY_SHA)
    before = """    logic hot_hit, hot_map_hit, hot_level_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value;
    assign hot_hit = hot_map_hit || hot_level_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value;"""
    after = """    logic hot_hit, hot_map_hit, hot_level_hit, hot_luma8_hit;
    logic [6:0] hot_context, hot_map_value, hot_level_value, hot_luma8_value;
    assign hot_hit = hot_map_hit || hot_level_hit || hot_luma8_hit;
    // The ranges are disjoint and each mirror supplies zero on a miss.
    assign hot_context = hot_map_value | hot_level_value | hot_luma8_value;
    avc_sony_luma8_map_hot_context hot_luma8_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_luma8_hit), .read_context(hot_luma8_value)
    );"""
    if entropy.count(before) != 1:
        raise ValueError("expected one pinned local context fan-in")
    name = "avc_sony_luma8_map_hot_context"
    return {ENTROPY: entropy.replace(before, after).encode(), f"{name}.sv": mirror_source(name, "LUMA8", (402, 416), (417, 425)),
            "au0_luma8_map_hot_monitor.sv": monitor_source()}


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
