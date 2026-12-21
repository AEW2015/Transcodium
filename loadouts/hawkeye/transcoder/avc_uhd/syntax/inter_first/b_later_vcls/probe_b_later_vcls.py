#!/usr/bin/env python3
"""Trace original Sony B VCLs 4–8 once and save a stock-checked oracle per slice."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
THIRD = HERE.parent / "b_full_third_vcl"
sys.path.insert(0, str(THIRD))
import probe_b_full_third as third


BASE, PICTURE, COLUMNS = third.BASE, third.PICTURE, third.PICTURE.COLUMNS
THIRD_PROOF = THIRD / "sony-b-full-third-vcl.json"
LATER = THIRD / "sony-b-later-vcls.json"
FINAL_START = third.LAST + 1
INDEX = "sony-b-later-source.json"
LOG = "b-later-full-probe.log"
DETAIL = re.compile(r"\b(HAWKEYE_(?:NEXT_(?:CABAC|LEVEL|MVD|MVD_CONTEXT|PRED|RECON)|B_NEXT_(?:MB|GRID)|"
                    r"B_RASTER_(?:SLICE|DIRECT)|B_SLICE_SUB)) ([^\n]+)")


def stock_later(ffmpeg, prefix, manifest, headers):
    width = PICTURE.WIDTH
    origin_y = headers[0]["picture_first_mb_y"] * 16
    count = headers[-1]["last_mb"] - FINAL_START + 1
    height = count // COLUMNS * 16
    decoded = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                       "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={width}:{height}:0:{origin_y}",
                                       "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                       "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=90)
    ordered = sorted(range(4), key=lambda index: manifest["packets"][index]["display_index"])
    size = width * height * 3 // 2
    BASE.require(len(decoded) == size * len(ordered), "stock B decode returned an unexpected picture count")
    begin = ordered.index(PICTURE.NATIVE_AU) * size
    picture = decoded[begin:begin + size]
    return [tuple(b"".join(picture[base + stride * (y * block + row) + x * block:
                                   base + stride * (y * block + row) + (x + 1) * block] for row in range(block))
                  for base, stride, block in ((0, width, 16), (width * height, width // 2, 8),
                                               (5 * width * height // 4, width // 2, 8)))
            for x, y in ((address % COLUMNS, address // COLUMNS) for address in range(count))]


def split_traces(log, paths, headers):
    end = headers[-1]["last_mb"]
    with ExitStack() as files, log.open() as stream:
        outputs = [files.enter_context(path.open("x")) for path in paths]
        slice_index = 0
        for line in stream:
            match = DETAIL.search(line)
            if match is None:
                continue
            tag, data = match.groups()
            fields = data.split()
            address_index = int(tag.startswith("HAWKEYE_NEXT_"))
            absolute = int(fields[address_index])
            BASE.require(FINAL_START <= absolute <= end, "later B source trace contains an unexpected address")
            if absolute > headers[slice_index]["last_mb"]:
                slice_index += 1
            start = headers[slice_index]["first_mb"]
            BASE.require(start <= absolute <= headers[slice_index]["last_mb"],
                         "later B source trace moved backwards across a VCL")
            fields[address_index] = str(absolute - start)
            print(tag, *fields, file=outputs[slice_index])


def inventory(log, stock, header, coarse):
    rows = PICTURE.first.raster.toprow.inventory(log, stock, {"exact_source_references": []})
    start, end = header["first_mb"], header["last_mb"]
    text = log.read_text()
    subtypes = {}
    for raw in re.findall(r"HAWKEYE_B_SLICE_SUB ([^\n]+)", text):
        index, *details = map(int, raw.split())
        subtypes.setdefault(index, []).append(details)
    for raw in re.findall(r"HAWKEYE_B_RASTER_DIRECT ([^\n]+)", text):
        index, list_id, part, ref, x, y = map(int, raw.split())
        rows[index].setdefault("direct_neighbors", []).append(
            {"list": list_id, "neighbor": "ABCD"[part], "reference": ref, "mv_qpel": [x, y]})
    luma4 = []
    for index, row in enumerate(rows):
        address = start + index
        row.update({"mb_address": address, "mb_y": address // COLUMNS, "mb_x": address % COLUMNS,
                    "source_slice": header["slice_number"]})
        BASE.require(not row["intra"] and row["weighted_bipred_idc"] == 0 and row["l1_count"] == 1 and
                     len(row["motion_grid"]) == 16 and all(
                         (item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) == (1, 0, 65536) for item in row["motion_grid"]) and
                     (not row["partition_8x8"] or subtypes[index] == [[part, 1, 0, 0, 1] for part in range(4)]) and
                     row["cabac"]["terminate"][3] == (address == end) and coarse[address][1] == header["slice_number"],
                     f"original decoded shape, reference, or slice membership differs at MB {address}")
        if row["cbp"] & 15 and not row["transform_8x8"]:
            luma4.append(address)
    BASE.require(len(rows) == header["macroblocks"] and len(luma4) == header["inter4_macroblocks"] and
                 luma4[0] == header["first_inter4_mb"] and rows[-1]["cabac"]["terminate"] == header["native_terminate"],
                 f"later B VCL {header['slice_number']} inventory differs from the original source")
    return rows, luma4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "third_oracle", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    original = json.loads(SPAN_SOURCE.read_text())
    previous = json.loads((THIRD / third.SOURCE).read_text())
    proof = json.loads(THIRD_PROOF.read_text())
    manifest = args.fixture / "packet_manifest.json"
    later = json.loads(LATER.read_text())["slices"]
    BASE.require(BASE.digest(args.prefix) == original["native_prefix_sha256"] and
                 BASE.digest(manifest) == original["packet_manifest_sha256"] and
                 BASE.digest(args.third_oracle / third.FULL) == previous["source_inventory_sha256"] and
                 proof["last_mb"] == third.LAST and proof["native_terminate"][-1] == 1,
                 "expected the sealed complete third B VCL and original camera inputs")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.third_oracle / "src", source)
    address = PICTURE.first.raster.ADDRESS
    selector = f"(sl->mb_y >= {third.START // COLUMNS} && {address} <= {third.LAST})"
    hashes = {}
    for name, expected in previous["source_taps"].items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and selector in text, f"sealed third B source tap differs: {name}")
        text = text.replace(selector, f"(sl->mb_y >= {FINAL_START // COLUMNS})")
        path.write_text(text.replace(f"({address} - {third.START})", address))
        hashes[name] = BASE.digest(path)
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    log = args.work / LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, log)
    coarse = third.picture_rows(log)
    BASE.require(third.picture_rows_digest(coarse) == previous["all_picture_rows_sha256"],
                 "expanded B probe changed the whole-picture source audit")
    paths = [args.work / f"b-vcl-{item['slice_number']}.log" for item in later]
    split_traces(log, paths, later)
    stock = stock_later(args.ffmpeg, args.prefix, json.loads(manifest.read_text()), later)
    receipts = []
    for path, header in zip(paths, later, strict=True):
        start, end = header["first_mb"], header["last_mb"]
        rows, inter4 = inventory(path, stock[start - FINAL_START:end - FINAL_START + 1], header, coarse)
        detail = args.work / f"sony-b-vcl-{header['slice_number']}-full.json"
        detail.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
        receipts.append({"slice_number": header["slice_number"], "first_mb": start, "last_mb": end,
                         "stock_ffmpeg_compared_macroblocks": len(rows), "source_inventory_sha256": BASE.digest(detail),
                         "inter4_addresses": inter4, "native_terminate": rows[-1]["cabac"]["terminate"]})
    report = args.work / INDEX
    report.write_text(json.dumps({"native_au": PICTURE.NATIVE_AU, "source_taps": hashes,
                                  "whole_picture_rows_sha256": third.picture_rows_digest(coarse),
                                  "prior_third_rtl_sha256": BASE.digest(THIRD_PROOF), "later_plan_sha256": BASE.digest(LATER),
                                  "slices": receipts}, indent=2) + "\n")
    print(report)


SPAN_SOURCE = third.SPAN.narrow.SOURCE


if __name__ == "__main__":
    main()
