#!/usr/bin/env python3
"""Locate the first original P-slice operation beyond the raster RTL's supported modes."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
RECTANGLES = {"P_L0_16x16", "P_L0_L0_16x8", "P_L0_L0_8x16"}


def inspect(log, first_address):
    modes = {int(address): kind for address, kind in re.findall(r"HAWKEYE_P_ROW_TYPE (\d+) (\S+)", log)}
    subparts = {(int(address), int(part)): kind
                for address, part, kind in re.findall(r"HAWKEYE_P_ROW_SUBPART (\d+) (\d+) (\S+)", log)}
    states = {(int(address), stage): tuple(map(int, fields.split()))
              for address, stage, fields in re.findall(r"HAWKEYE_NEXT_CABAC 3 (\d+) (\w+) ([^\n]+)", log)}
    last = max(address for address, stage in states if stage == "terminate")
    modes_before_boundary = Counter()
    for address in range(first_address, last + 1):
        skip = states[address, "skip"][3] != 0
        kind = "P_Skip" if skip else modes[address]
        cbp = 0 if skip else states[address, "cbp"][3]
        tx = 0 if skip else states[address, "tx"][3]
        block_shapes = [subparts[address, part] for part in range(4)] if kind == "P_8x8" else []
        if kind not in RECTANGLES | {"P_8x8", "P_Skip"}:
            pending = "intra macroblock dispatch and prediction within a live P slice"
        elif block_shapes and block_shapes != ["8x8"] * 4:
            pending = "P_8x8 with smaller motion subpartitions"
        elif cbp & 15 and not tx:
            pending = "coded inter 4x4 luma residual and reconstruction"
        else:
            modes_before_boundary[kind] += 1
            continue
        checkpoints = {stage: state for (mb, stage), state in states.items() if mb == address}
        if kind.startswith("I_"):
            # The oracle's shared post-motion marker follows intra mode syntax
            # here. The MV-cache fields at that marker belong to earlier work.
            checkpoints["post_intra_modes"] = checkpoints.pop("mvd")[:3]
        return {"inspection_started_at_macroblock": first_address, "last_oracle_macroblock": last,
                "stock_mode_counts_before_boundary": dict(sorted(modes_before_boundary.items())),
                "first_unsupported_macroblock": {
                    "address": address, "x": address % 240, "y": address // 240, "type": kind,
                    "coded_pattern": cbp, "luma_transform_size": (8 if tx else 4) if cbp & 15 else None,
                    "subpartitions": block_shapes, "unsupported_operation": pending,
                    "previous_stock_terminate_bits_range_offset": states[address - 1, "terminate"][:3],
                    "stock_cabac_checkpoints": checkpoints,
                }}
    raise ValueError("source trace ended before a distinct unsupported operation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle_work", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    first = json.loads((HERE / "sony-p-raster-reconstruction.json").read_text())
    stock = json.loads((args.oracle_work / "oracle-source.json").read_text())
    for field in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        if stock[field] != first["stock_oracle"][field]:
            raise ValueError("expected an extended probe of the same native source and FFmpeg archive")
    report = inspect((args.oracle_work / "p-raster-probe.log").read_text(), first["last_macroblock_address"] + 1)
    with args.output.open("x") as stream:
        stream.write(json.dumps({"scope": "Stock source continuation after the two verified raster rows", "stock_oracle": stock, **report},
                                indent=2) + "\n")


if __name__ == "__main__":
    main()
