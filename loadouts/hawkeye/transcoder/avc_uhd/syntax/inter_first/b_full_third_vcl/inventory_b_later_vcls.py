#!/usr/bin/env python3
"""Inventory original B slices 4–8 from the captured source decode."""

import argparse
from collections import Counter
from itertools import groupby
import json
from pathlib import Path

from probe_b_full_third import BASE, HERE, LAST, LOG, PICTURE, SOURCE, SPAN, picture_rows, picture_rows_digest


def shape(row):
    if row[4]:
        return "I_8x8" if row[10] else "intra_other"
    name, = (name for name, flag in zip(("16x16", "16x8", "8x16", "8x8"), row[5:9], strict=True) if flag)
    return name


def luma4(row):
    return bool(not row[4] and row[9] & 15 and not row[10])


def block(row):
    return {"address": row[0], "shape": shape(row), "skipped": bool(row[2]), "spatial_direct": bool(row[3] and row[17]),
            "coded_block_pattern": row[9], "transform_8x8": bool(row[10]), "qp": row[11],
            "left_available_at_slice_start": False, "top_available_at_slice_start": False}


def inventory(work):
    log = work / LOG
    source = json.loads((HERE / SOURCE).read_text())
    original = json.loads(SPAN.narrow.SOURCE.read_text())
    rows = picture_rows(log)
    BASE.require(picture_rows_digest(rows) == source["all_picture_rows_sha256"] and original["slices"][2]["last_mb"] == LAST,
                 "expected the sealed original whole-picture audit")
    slices = []
    for header in original["slices"][3:]:
        start, end = header["first_mb"], header["last_mb"]
        window = rows[start:end + 1]
        BASE.require(start % PICTURE.COLUMNS == 0 and all(row[1] == header["slice_index"] + 1 for row in window),
                     f"source VCL membership or row alignment differs at MB {start}")
        inter4 = [row for row in window if luma4(row)]
        remaining = {category: count for category, count in header["unsupported_counts"].items()
                     if category != "coded 4x4 luma residual"}
        transitions = Counter((luma4(current), luma4(following)) for current, following in zip(window, window[1:]))
        runs = [sum(1 for _ in group) for active, group in groupby(window, key=luma4) if active]
        slices.append({"slice_number": header["slice_index"] + 1, "first_mb": start, "last_mb": end,
                       "picture_first_mb_x": 0, "picture_first_mb_y": header["picture_first_mb_y"],
                       "macroblocks": len(window), "cabac_init_idc": header["cabac_init_idc"],
                       "slice_qp_y": header["slice_qp_y"], "initial_cabac_offset": header["initial_cabac_offset"],
                       "cabac_rbsp_byte_offset": header["cabac_rbsp_byte_offset"],
                       "cabac_payload_bytes": header["rbsp_bytes"] - header["cabac_rbsp_byte_offset"],
                       "cabac_rbsp_payload_sha256": header["cabac_rbsp_payload_sha256"],
                       "first_macroblock": block(window[0]), "native_terminate": header["native_terminate"],
                       "inter4_macroblocks": len(inter4), "first_inter4_mb": inter4[0][0] if inter4 else None,
                       "inter4_to_inter4_transitions": transitions[(True, True)],
                       "inter4_to_8x8_or_zero_luma_transitions": transitions[(True, False)],
                       "longest_inter4_run": max(runs, default=0), "intra_macroblocks": header["intra"],
                       "l0_motion_macroblocks": header["l0_motion_macroblocks"], "weighted_macroblocks": header["weighted_macroblocks"],
                       "other_l1_reference_macroblocks": header["l1_other_reference_macroblocks"],
                       "remaining_source_shape_gaps": remaining})
    return {"native_au": PICTURE.NATIVE_AU, "source_only": True, "first_mb": slices[0]["first_mb"],
            "last_mb": slices[-1]["last_mb"], "source_macroblocks": sum(item["macroblocks"] for item in slices),
            "inter4_macroblocks": sum(item["inter4_macroblocks"] for item in slices),
            "full_picture_source_sha256": BASE.digest(SPAN.narrow.SOURCE), "slices": slices}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle_work", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(json.dumps(inventory(args.oracle_work), indent=2))
