#!/usr/bin/env python3
"""Trace the original slice-3 span from its VCL start to the first coded inter 4x4."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
INTRA = HERE.parent / "b_intra"
sys.path.insert(0, str(INTRA))
import probe_b_intra as narrow


BASE, START, TARGET, COLUMNS = narrow.BASE, narrow.START, narrow.TARGET, narrow.COLUMNS
LAST, ROWS = 8913, 5
COUNT = LAST - START + 1
PROBE_LOG = "b-intra-span.log"
FULL = "sony-b-intra-span-full.json"
SOURCE = "sony-b-intra-span-source.json"
CONTINUOUS = INTRA / "sony-b-intra-continuous.json"


def stock_span(ffmpeg, prefix, manifest, count=COUNT):
    row_count = max(ROWS, (count + COLUMNS - 1) // COLUMNS)
    width, height, y = narrow.FRAME_WIDTH, row_count * 16, (START // COLUMNS) * 16
    output = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={width}:{height}:0:{y}",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=60)
    indices = sorted(range(4), key=lambda item: manifest["packets"][item]["display_index"])
    size = width * height * 3 // 2
    BASE.require(len(output) == len(indices) * size, "stock decoder returned an unexpected original picture count")
    begin = indices.index(narrow.picture.NATIVE_AU) * size
    picture = output[begin:begin + size]
    return [tuple(b"".join(picture[base + stride * (y * block + row) + x * block:
                                   base + stride * (y * block + row) + (x + 1) * block] for row in range(block))
                  for base, stride, block in ((0, width, 16), (width * height, width // 2, 8),
                                               (5 * width * height // 4, width // 2, 8)))
            for x, y in ((address % COLUMNS, address // COLUMNS) for address in range(count))]


def inventory(log, stock, previous, *, allowed_luma4=()):
    rows = narrow.picture.first.raster.toprow.inventory(log, stock, {"exact_source_references": []})
    text = log.read_text()
    for index, row in enumerate(rows):
        row.update({"mb_address": START + index, "mb_x": index % COLUMNS, "mb_y": (START + index) // COLUMNS, "source_slice": 3})
    for raw in re.findall(r"HAWKEYE_B_RASTER_DIRECT ([^\n]+)", text):
        index, list_id, part, ref, x, y = map(int, raw.split())
        rows[index].setdefault("direct_neighbors", []).append(
            {"list": list_id, "neighbor": "ABCD"[part], "reference": ref, "mv_qpel": [x, y]})
    BASE.require(rows[:len(previous)] == previous and [row["mb_address"] for row in rows if row["intra"]] == [TARGET],
                 "expanded third-slice oracle changed the sealed intra prefix")
    subtypes = {}
    for raw in re.findall(r"HAWKEYE_B_SLICE_SUB ([^\n]+)", text):
        index, *detail = map(int, raw.split())
        subtypes.setdefault(index, []).append(detail)
    for index, row in enumerate(rows):
        BASE.require(row["intra"] or
                     (row["weighted_bipred_idc"] == 0 and row["l1_count"] == 1 and
                      len(row["motion_grid"]) == 16 and all(item["list"] == 1 and item["ref_idx"] == 0 and
                                                            item["ffmpeg_ref_poc"] == 65536 for item in row["motion_grid"]) and
                      (row["transform_8x8"] or not (row["cbp"] & 15) or row["mb_address"] in allowed_luma4) and
                      (not row["partition_8x8"] or subtypes[index] == [[part, 1, 0, 0, 1] for part in range(4)])),
                     f"original source exceeds the current prediction or transform path at MB {START + index}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "previous", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    receipt = json.loads((INTRA / narrow.RECEIPT).read_text())
    continuous = json.loads(CONTINUOUS.read_text())
    previous = args.previous / narrow.FULL
    manifest = args.fixture / "packet_manifest.json"
    audit = json.loads(narrow.SOURCE.read_text())
    BASE.require(continuous["continued_from_first_vcl"] and continuous["last_verified_macroblock"] == 7951 and
                 BASE.digest(previous) == receipt["source_inventory_sha256"] and BASE.digest(args.prefix) == receipt["source_prefix_sha256"] and
                 BASE.digest(manifest) == audit["packet_manifest_sha256"] and
                 audit["slices"][2]["first_by_reason"]["coded 4x4 luma residual"]["address"] == LAST + 1,
                 "sealed continuous B intra prefix or the original 4x4 boundary changed")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.previous / "src", source)
    selector = f"(sl->mb_y >= {START // COLUMNS} && {narrow.picture.first.raster.ADDRESS} <= {LAST})"
    hashes = {}
    for name, expected in receipt["source_taps"].items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and narrow.DETAIL in text, f"sealed B intra source tap changed: {name}")
        path.write_text(text.replace(narrow.DETAIL, selector))
        hashes[name] = BASE.digest(path)
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    log = args.work / PROBE_LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, log)
    stock = stock_span(args.ffmpeg, args.prefix, json.loads(manifest.read_text()))
    rows = inventory(log, stock, json.loads(previous.read_text())["rows"])
    full = args.work / FULL
    full.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    output = args.work / SOURCE
    output.write_text(json.dumps({"original_access_unit": narrow.picture.NATIVE_AU, "first_mb": START, "last_mb": LAST,
                                  "stock_ffmpeg_compared_macroblocks": len(rows), "source_taps": hashes,
                                  "source_inventory_sha256": BASE.digest(full), "previous_continuous_sha256": BASE.digest(CONTINUOUS),
                                  "first_coded_luma4_mb": LAST + 1, "last_terminate": rows[-1]["cabac"]["terminate"]},
                                 indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
