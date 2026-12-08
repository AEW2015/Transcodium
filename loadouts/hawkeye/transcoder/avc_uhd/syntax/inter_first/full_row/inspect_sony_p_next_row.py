#!/usr/bin/env python3
"""Inventory original Sony AU3 row 1 and its enclosing slice without RTL changes."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess


HERE = Path(__file__).resolve().parent
TYPE = {">": "P_L0_16x16", ">-": "P_L0_L0_16x8", ">|": "P_L0_L0_8x16", ">+": "P_8x8", "S": "P_Skip"}


def source_headers(path):
    packet_pattern = r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n"
    packet = re.split(packet_pattern, path.read_text())[4]
    slices = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packet)[1:]
    observations = []
    for body in slices:
        fields = {name: int(value) for name, value in re.findall(r"\s(\w+)\s+[01]+ = (-?\d+)", body)}
        observations.append({key: fields[key] for key in (
            "first_mb_in_slice", "slice_type", "pic_parameter_set_id", "pic_order_cnt_lsb", "disable_deblocking_filter_idc",
            "cabac_init_idc", "num_ref_idx_active_override_flag", "num_ref_idx_l0_active_minus1", "slice_qp_delta")})
    if len(observations) != 8 or any(row["slice_type"] != 5 or row["pic_order_cnt_lsb"] != 3 or
                                     row["disable_deblocking_filter_idc"] != 1 or row["num_ref_idx_l0_active_minus1"] != 0 or
                                     row["num_ref_idx_active_override_flag"] != 1 for row in observations):
        raise ValueError("unexpected original AU3 slice metadata")
    return observations


def row_types(ffmpeg, prefix):
    answer = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "debug", "-debug", "mb_type", "-xerror",
                             "-threads", "1", "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, check=True, timeout=30).stderr
    text = answer.split("New frame, type: P", 1)[1].splitlines()[3].split("]", 1)[1]
    if text[:6].strip() != "16" or len(text[6:]) != 3 * 240:
        raise ValueError("missing the second row of the original P picture")
    return [TYPE[text[index:index + 2].strip()] for index in range(6, len(text), 3)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("headers", "prefix", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    sealed = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    prefix_sha = sha256(args.prefix.read_bytes()).hexdigest()
    if prefix_sha != sealed["native_source_prefix_sha256"]:
        raise ValueError("expected the sealed original Sony first-four-AU prefix")
    slices = source_headers(args.headers)
    if (slices[0]["first_mb_in_slice"], slices[1]["first_mb_in_slice"]) != (0, 3840):
        raise ValueError("unexpected slice boundary between the first two macroblock rows")
    modes = row_types(args.ffmpeg, args.prefix)
    skips = [x for x, mode in enumerate(modes) if mode == "P_Skip"]
    inventory_path = HERE.parent / "row" / "sony-p-row-source-inventory.json"
    inventory_bytes = inventory_path.read_bytes()
    row0 = json.loads(inventory_bytes)["per_macroblock"]
    above, previous = row0[0], row0[-1]
    output = {"source_prefix_sha256": prefix_sha, "native_au": 3, "macroblock_y": 1, "macroblock_addresses": [240, 479],
              "slice_index": 0, "au3_slice_headers": slices, "stock_ffmpeg_row_type_counts": dict(sorted(Counter(modes).items())),
              "first_macroblock_type": modes[0], "skipped_macroblock_x": skips,
              "skipped_macroblock_addresses": [240 + x for x in skips],
              "previous_row_inventory_sha256": sha256(inventory_bytes).hexdigest(),
              "first_macroblock_entry_state": {
                  "cabac_bits_range_offset": previous["post_terminate_bits_range_offset"],
                  "previous_raster_qp": previous["qp"], "previous_raster_qp_delta": previous["qp_delta"],
                  "left_available": False, "top_available": True, "top_right_present_in_same_slice": True,
                  "top_cbp": above["cbp"], "top_luma_transform_size": above["luma_transform_size"], "skip_context": 12,
              },
              "reference": {"active_l0_references_in_slice": 1, "reference_index": 0, "reference_au": 0},
              "requirements": [
                  "Advance row and macroblock origin at address 240 while retaining the live CABAC state, context bank, and previous raster-order QP.",
                  "Clear left availability at x=0 while retaining raster-order QP separately. Use same-slice top entries and select top-right or the top-left fallback as required by the partition.",
                  "Retain a bottom-edge motion, reference, and absolute-MVD record per 4x4 position across the preceding row. Read the appropriate positions for the next rectangle and for P_Skip.",
                  "Retain top skip, luma bottom-edge CBP, chroma pattern and coded edges, and transform size for next-row CABAC contexts.",
                  "Handle P_Skip at address 277, including its inferred motion, implied reference, predictor-only pixels, and terminate bin.",
                  "Keep the original AU 0 I420 reference surface valid through all current-slice reads. Route reconstructed pixels to a separate current surface.",
                  "Bypass deblocking for this original AU 3 because all eight slice headers carry disable_deblocking_filter_idc 1.",
              ]}
    with args.output.open("x") as stream:
        stream.write(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
