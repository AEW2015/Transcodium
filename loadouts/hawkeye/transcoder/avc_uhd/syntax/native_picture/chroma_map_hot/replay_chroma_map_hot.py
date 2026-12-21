#!/usr/bin/env python3
"""Replay the exact LUMA8-hot VCL4 with disjoint local chroma SIG/LAST contexts."""

from stage_chroma_map_hot import LUMA8, overlay
from replay_luma8_map_hot import run_mirror


CONTROL = LUMA8 / "sony-au0-luma8-map-hot-vcl4.json"
CONTROL_SHA = "a4faef077a4a2815f0b0b6db4978982b4a46a2d98c80e6969f1539e3e6860f7a"


if __name__ == "__main__":
    run_mirror(__doc__, overlay, CONTROL, CONTROL_SHA, "chroma", 34)
