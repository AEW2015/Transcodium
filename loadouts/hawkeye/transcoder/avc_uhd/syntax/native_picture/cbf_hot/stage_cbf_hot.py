#!/usr/bin/env python3
"""Overlay the local CBF context mirror on the sealed paired Sony VCL4 scheduler."""

from hashlib import sha256
from pathlib import Path


HERE = Path(__file__).resolve().parent
ENTROPY = "avc_i_row_cross_entropy.sv"
ENTROPY_SHA = "42b70ecfb6703b09fea327c4e6b553a2c65f1aee1daefe2357420f0b63d6cc42"
LEAVES = ("avc_sony_cbf_hot_context.sv", "au0_cbf_hot_monitor.sv")


def change(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one original CBF context anchor for {old!r}")
    return source.replace(old, new)


def replacements(original):
    if sha256(original).hexdigest() != ENTROPY_SHA:
        raise ValueError("CBF mirror requires the sealed post-I16-pair entropy scheduler")
    source = original.decode()
    source = change(source, "    assign hot_hit = hot_map_hit", """    logic hot_cbf_hit;
    logic [6:0] hot_cbf_value;
    assign hot_hit = hot_cbf_hit || hot_map_hit""")
    source = change(source, "    assign hot_context = hot_map_value", "    assign hot_context = hot_cbf_value | hot_map_value")
    source = change(source, "    avc_sony_luma8_level_hot_context hot_luma8_level_context (", """    // Keep the global bank updated for slow generic reads. The existing
    // bridge forwards retiring same-index writes before any mirror read.
    avc_sony_cbf_hot_context hot_cbf_context (
        .clk, .reset(local_rst),
        .write_valid(arithmetic_active && update_valid[owner]), .write_index(update_index[owner]),
        .write_context({update_state[owner], update_mps[owner]}),
        .read_index(request_context), .read_hit(hot_cbf_hit), .read_context(hot_cbf_value)
    );
    avc_sony_luma8_level_hot_context hot_luma8_level_context (""")
    return {ENTROPY: source.encode(), **{leaf: (HERE / leaf).read_bytes() for leaf in LEAVES}}


def compose_disjoint(original, other):
    """Combine independently staged overlays over the same sealed paired deck."""
    local = replacements(original)
    overlap = local.keys() & other.keys()
    if overlap:
        raise ValueError(f"source overlays both replace: {', '.join(sorted(overlap))}")
    return {**local, **other}
