#!/usr/bin/env python3
"""Replay original VCL4 with a local chroma level context mirror."""

from stage_chroma_level_hot import HERE, overlay
from replay_luma8_map_hot import run_context_mirror


CONTROL = HERE.parent / "chroma_map_turnover/sony-au0-chroma-map-turnover-vcl4.json"
CONTROL_SHA = "9fd87377de05cd9223470ac43b96f5427dc09826c146c76f90db108e76c7f221"


if __name__ == "__main__":
    run_context_mirror(__doc__, overlay, CONTROL, CONTROL_SHA, "chroma-level", ("chroma_levels",), 19)
