#!/usr/bin/env python3
"""Trace the first coded B inter 4x4 target and the following 8x8 block."""

import argparse
import json
from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
SPAN = HERE.parent / "b_intra_span"
sys.path.insert(0, str(SPAN))
import probe_b_intra_span as span


BASE, START, COLUMNS = span.BASE, span.START, span.COLUMNS
TARGET, LAST = span.LAST + 1, span.LAST + 2
LOG = "b-inter-luma4-probe.log"
FULL = "sony-b-inter-luma4-full.json"
SOURCE = "sony-b-inter-luma4-source.json"
PREFIX = SPAN / "sony-b-intra-span.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "previous", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    receipt = json.loads((SPAN / span.SOURCE).read_text())
    previous = args.previous / span.FULL
    manifest = args.fixture / "packet_manifest.json"
    picture = json.loads(span.narrow.SOURCE.read_text())
    previous_rtl = json.loads(PREFIX.read_text())
    BASE.require(BASE.digest(previous) == receipt["source_inventory_sha256"] and previous_rtl["last_mb"] == TARGET - 1 and
                 BASE.digest(args.prefix) == picture["native_prefix_sha256"] and BASE.digest(manifest) == picture["packet_manifest_sha256"],
                 "expected the sealed native B prefix through the first 4x4 boundary")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.previous / "src", source)
    selector = f"(sl->mb_y >= {START // COLUMNS} && {span.narrow.picture.first.raster.ADDRESS} <= {span.LAST})"
    extended = selector.replace(f"<= {span.LAST})", f"<= {LAST})")
    hashes = {}
    for name, expected in receipt["source_taps"].items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and selector in text, f"sealed B prefix probe changed: {name}")
        path.write_text(text.replace(selector, extended))
        hashes[name] = BASE.digest(path)
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    log = args.work / LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, log)
    stock = span.stock_span(args.ffmpeg, args.prefix, json.loads(manifest.read_text()), count=LAST - START + 1)
    rows = span.inventory(log, stock, json.loads(previous.read_text()), allowed_luma4=(TARGET,))
    target, following = rows[-2:]
    BASE.require(target["mb_address"] == TARGET and target["direct"] and target["cbp"] == 14 and
                 not target["transform_8x8"] and target["qp"] == 21 and
                 following["mb_address"] == LAST and following["direct"] and following["transform_8x8"],
                 "expected native B Direct inter 4x4 followed by Direct inter 8x8")
    raw = args.work / FULL
    raw.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    output = args.work / SOURCE
    output.write_text(json.dumps({"native_au": span.narrow.picture.NATIVE_AU, "source_taps": hashes,
                                  "source_inventory_sha256": BASE.digest(raw), "prior_b_span_rtl_sha256": BASE.digest(PREFIX),
                                  "first_mb": START, "last_mb": LAST, "stock_checked_macroblocks": len(rows),
                                  "target": {"mb_address": TARGET, "spatial_direct": True, "coded_block_pattern": target["cbp"],
                                             "transform_8x8": False, "qp": target["qp"], "cabac": target["cabac"],
                                             "motion_vector_qpel": [target["motion_grid"][0]["mv_x_qpel"], target["motion_grid"][0]["mv_y_qpel"]],
                                             "reconstruction_plane_sha256": target["reconstruction_plane_sha256"]},
                                  "following": {"mb_address": LAST, "spatial_direct": True, "transform_8x8": True,
                                                "cabac": following["cabac"]}}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
