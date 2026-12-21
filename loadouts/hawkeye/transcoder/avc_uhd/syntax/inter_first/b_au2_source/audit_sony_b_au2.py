#!/usr/bin/env python3
"""Audit native Sony AU2 B slice headers, reference surfaces, and coarse macroblock shapes."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
INTER = HERE.parent
AVC = HERE.parents[2]
sys.path[:0] = [str(AVC / "reference"), str(INTER / "b_dispatch")]
from test_reference_pictures import Vectors, default_heads, digest, require, sony_pictures, stock_sets
from probe_b_picture import COLUMNS, ROW_COUNT, SOURCE_PICTURE, WIDTH, first_rtl


AU2 = 2
TOTAL = COLUMNS * ROW_COUNT
FRAME_BYTES = WIDTH * ROW_COUNT * 16 * 3 // 2
TRACE = re.compile(r"\[h264 @ [^\]]+\] New frame, type: ([PBI])\n")
DEBUG_ROW = re.compile(r"\[h264 @ [^\]]+\] (?:\s*\d+ )?(.{720})")
ROW_PATTERN = re.compile(r"(?:[iAIDdSX<>](?: |\+|\||-)[ fF]){240}")


def original_slices(headers, fixture, inventory):
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", headers.read_text())[1:]
    sections = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[AU2])[1:]
    require(len(sections) == 8, "expected eight original Sony AU2 slice headers")
    _, qp_base, _, _ = first_rtl.BASE.trace_sources(headers)
    slices = []
    for body in sections:
        fields = re.findall(r"(?m)^\[trace_headers @ [^\]]+\]\s+(\d+)\s+(\w+)\s+[01]+ = (-?\d+)", body)
        values = {name: int(value) for _, name, value in fields}
        constraints = {"slice_type": 6, "pic_parameter_set_id": 3, "frame_num": 1, "pic_order_cnt_lsb": 31,
                       "cabac_init_idc": 0, "direct_spatial_mv_pred_flag": 1, "disable_deblocking_filter_idc": 1,
                       "num_ref_idx_active_override_flag": 1, "num_ref_idx_l0_active_minus1": 0,
                       "num_ref_idx_l1_active_minus1": 0, "ref_pic_list_modification_flag_l0": 0,
                       "ref_pic_list_modification_flag_l1": 0, "nal_ref_idc": 0}
        start = values["first_mb_in_slice"]
        require(all(values[name] == value for name, value in constraints.items()) and start % COLUMNS == 0,
                f"unexpected Sony AU2 slice header at MB {start}")
        alignment = [int(bit) + 1 for bit, name, value in fields if name == "cabac_alignment_one_bit" and value == "1"]
        require(alignment and alignment[-1] > 8 and alignment[-1] % 8 == 0, f"incorrect native CABAC alignment at MB {start}")
        offset = alignment[-1] // 8 - 1
        rbsp = first_rtl.BASE.row.original_nal(fixture, inventory, {"au": AU2, "first_mb": start})
        cabac = rbsp[offset:]
        slices.append({"first_mb": start, "slice_qp_y": qp_base[3] + values["slice_qp_delta"], "cabac_rbsp_byte_offset": offset,
                       "cabac_payload_bytes": len(cabac), "cabac_sha256": sha256(cabac).hexdigest(),
                       "initial_cabac_offset": int.from_bytes(cabac[:2], "big") >> 7})
    require([item["first_mb"] for item in slices] == sorted({item["first_mb"] for item in slices}) and slices[0]["first_mb"] == 0,
            "Sony AU2 VCL starts are duplicated or out of order")
    for index, item in enumerate(slices):
        item["last_mb"] = (slices[index + 1]["first_mb"] if index + 1 < len(slices) else TOTAL) - 1
    return slices


def stock_source(ffmpeg, prefix, log_path, order):
    command = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-v", "repeat+debug", "-xerror", "-threads", "1",
               "-debug", "mb_type+mmco", "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough",
               "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-threads:v", "1", "-f", "rawvideo", "-"]
    with log_path.open("xb") as log:
        output = subprocess.run(command, stdout=subprocess.PIPE, stderr=log, check=True, timeout=90).stdout
    require(len(output) == FRAME_BYTES * len(order), "unexpected initial stock picture count")
    frames = dict(zip(order, (sha256(output[index:index + FRAME_BYTES]).hexdigest()
                             for index in range(0, len(output), FRAME_BYTES)), strict=True))
    text = log_path.read_text()
    sections = TRACE.split(text)[1:]
    require(len(sections) == len(order) * 2 and sections[::2] == ["B", "B", "I", "P"],
            "stock macroblock maps are out of presentation order")
    body = sections[2 * order.index(AU2) + 1]
    rows = [match[1] for line in body.splitlines() if (match := DEBUG_ROW.fullmatch(line)) and ROW_PATTERN.fullmatch(match[1])]
    require(len(rows) == ROW_COUNT, "incomplete stock AU2 macroblock map")
    cells = [row[x:x + 3] for row in rows for x in range(0, 720, 3)]
    return frames, text, cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    manifest = args.fixture / "packet_manifest.json"
    inventory = json.loads(manifest.read_text())
    source = json.loads((INTER / "b_dispatch" / SOURCE_PICTURE).read_text())
    require((digest(manifest), digest(args.prefix)) == (source["packet_manifest_sha256"], source["native_prefix_sha256"]),
            "expected the original Sony packet manifest and prefix")
    pictures = sony_pictures(args.headers.read_text(), inventory)[:4]
    order = sorted(range(len(pictures)), key=lambda index: inventory["packets"][index]["display_index"])
    slices = original_slices(args.headers, args.fixture, inventory)
    control = Vectors()
    for picture in pictures[:AU2]:
        control.picture(picture)
    references = default_heads(control.dpb, pictures[AU2])
    frames, stock, cells = stock_source(args.ffmpeg, args.prefix, args.work / "private-stock-au2-mb.log", order)
    dpb = stock_sets(stock, pictures)
    require([entry.surface for entry in references] == [0, 0] and dpb[AU2 - 1] == dpb[AU2] == [(0, 0)] and
            frames[0] == digest(args.reference), "unexpected original AU2 reference heads or pinned AU0 surface")
    for item in slices:
        start, end = item["first_mb"], item["last_mb"]
        item["stock_debug_geometry_counts"] = dict(sorted(Counter(cells[start:end + 1]).items()))
    require(all(cell[0] in "<DdXi" and (cell[0] != "X" or cell[1] == "+") for cell in cells),
            "stock AU2 map contains an unexpected aggregate direction")
    intra = [index for index, item in enumerate(cells) if item[0] == "i"]
    grid = [index for index, item in enumerate(cells) if item[1] == "+"]
    packet = inventory["packets"][AU2]
    output = args.work / "sony-b-au2-source.json"
    report = {"native_au": AU2, "presentation_index": packet["display_index"], "pts": packet["pts"], "dts": packet["dts"],
              "time_base": inventory["time_base"], "signed_poc": pictures[AU2].poc, "nonreference_picture": not pictures[AU2].reference,
              "source_prefix_sha256": digest(args.prefix), "packet_manifest_sha256": digest(manifest),
              "unweighted_spatial_direct": True, "active_reference_au_by_list": [item.surface for item in references],
              "required_local_au0_i420_sha256": frames[0], "stock_au2_i420_sha256": frames[AU2],
              "stock_macroblock_map_sha256": sha256("".join(cells).encode()).hexdigest(),
              "stock_macroblocks": len(cells), "intra_mb_addresses": intra, "inter_8x8_grid_addresses": grid,
              "macroblock_census_scope": "Stock aggregate geometry. Exact per-subpartition lists, intra size and transform syntax need the detailed source tap.",
              "slices": slices}
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
