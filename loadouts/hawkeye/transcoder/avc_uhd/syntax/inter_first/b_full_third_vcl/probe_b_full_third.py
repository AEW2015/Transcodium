#!/usr/bin/env python3
"""Trace the complete original third B VCL and retain whole-picture syntax metadata."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys


HERE = Path(__file__).resolve().parent
BOUNDARY = HERE.parent / "b_inter_luma4"
sys.path.insert(0, str(BOUNDARY))
import probe_b_inter_luma4 as boundary


BASE, SPAN = boundary.BASE, boundary.span
START, LAST = boundary.START, 11999
COUNT = LAST - START + 1
PICTURE = SPAN.narrow.picture
LOG = "b-full-third-vcl-probe.log"
FULL = "sony-b-full-third-vcl-full.json"
SOURCE = "sony-b-full-third-vcl-source.json"


def picture_rows(log):
    rows = [tuple(map(int, match.split())) for match in re.findall(r"HAWKEYE_B_PICTURE_MB ([^\n]+)", log.read_text())]
    BASE.require([row[0] for row in rows] == list(range(32400)), "original whole-picture B addresses changed")
    return rows


def picture_rows_digest(rows):
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "previous", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    previous_receipt = json.loads((BOUNDARY / boundary.SOURCE).read_text())
    sealed_rtl = BOUNDARY / "sony-b-inter-luma4.json"
    previous_inventory = args.previous / boundary.FULL
    original = json.loads(SPAN.narrow.SOURCE.read_text())
    native = original["slices"][2]
    manifest_path = args.fixture / "packet_manifest.json"
    BASE.require(BASE.digest(args.prefix) == original["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == original["packet_manifest_sha256"] and native["last_mb"] == LAST and
                 BASE.digest(previous_inventory) == previous_receipt["source_inventory_sha256"] and
                 json.loads(sealed_rtl.read_text())["following"]["mb_address"] == boundary.LAST,
                 "expected exact Sony B source and sealed inter4 transition")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.previous / "src", source)
    selector = f"(sl->mb_y >= {START // boundary.COLUMNS} && {PICTURE.first.raster.ADDRESS} <= {boundary.LAST})"
    full_selector = selector.replace(f"<= {boundary.LAST})", f"<= {LAST})")
    hashes = {}
    for name, expected in previous_receipt["source_taps"].items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and selector in text, f"sealed B inter4 probe differs: {name}")
        path.write_text(text.replace(selector, full_selector))
        hashes[name] = BASE.digest(path)
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    log = args.work / LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, log)
    coarse = picture_rows(log)
    luma4 = [row[0] for row in coarse[START:LAST + 1] if not row[4] and row[9] & 15 and not row[10]]
    BASE.require(luma4[0] == boundary.TARGET and len(luma4) == native["unsupported_counts"]["coded 4x4 luma residual"],
                 "inter 4x4 source scope differs from the eight-slice inventory")
    stock = SPAN.stock_span(args.ffmpeg, args.prefix, json.loads(manifest_path.read_text()), count=COUNT)
    rows = SPAN.inventory(log, stock, json.loads(previous_inventory.read_text()), allowed_luma4=luma4)
    BASE.require(len(rows) == COUNT and rows[-1]["cabac"]["terminate"] == native["native_terminate"] and
                 all(row["cabac"]["terminate"][3] == (index == COUNT - 1) for index, row in enumerate(rows)),
                 "native complete third B VCL did not present its original positive terminator")
    full = args.work / FULL
    full.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    output = args.work / SOURCE
    output.write_text(json.dumps({"native_au": PICTURE.NATIVE_AU, "first_mb": START, "last_mb": LAST,
                                  "stock_ffmpeg_compared_macroblocks": COUNT, "source_taps": hashes,
                                  "b_inter4_prefix_sha256": BASE.digest(sealed_rtl),
                                  "source_inventory_sha256": BASE.digest(full), "inter4_addresses": luma4,
                                  "native_terminate": rows[-1]["cabac"]["terminate"],
                                  "all_picture_rows_sha256": picture_rows_digest(coarse)},
                                 indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
