#!/usr/bin/env python3
"""Trace every macroblock and the positive terminator of native Sony AU2 VCL1."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REENTRY = HERE.parent / "b_au2_after_prefix"
sys.path.insert(0, str(REENTRY))
import probe_sony_b_au2_reentry as previous
from probe_sony_b_au2_reentry import ADDRESS, AU2, COLUMNS, digest, require, sealed
from audit_sony_b_au2 import FRAME_BYTES, WIDTH


THIRD_INTRA = 1967
TARGETS = (*previous.TARGETS, THIRD_INTRA)
LAST = 3839
ROWS = "private-au2-first-vcl-rows.json"
DETAIL = "private-au2-first-vcl-details.log"
REPORT = "sony-b-au2-first-vcl-source.json"
RAW = "private-au2-first-vcl.log"


def instrument(source, pinned):
    hashes = {}
    old = f"({ADDRESS} <= {previous.LAST})"
    for filename, checksum in pinned.items():
        path = source / "libavcodec" / filename
        text = path.read_text()
        require(digest(path) == checksum and old in text, f"sealed AU2 reentry source differs in {filename}")
        text = text.replace(old, f"({ADDRESS} <= {LAST})")
        if filename == "h264_cabac.c":
            targets = lambda addresses: "(" + " || ".join(f"{ADDRESS} == {address}" for address in addresses) + ")"
            require(text.count(targets(previous.TARGETS)) == 4, "sealed AU2 intra taps changed")
            text = text.replace(targets(previous.TARGETS), targets(TARGETS))
        path.write_text(text)
        hashes[filename] = digest(path)
    return hashes


def stock_macroblocks(ffmpeg, prefix, order, frame_hash):
    raw = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                   "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo",
                                   "-pix_fmt", "yuv420p", "-threads:v", "1", "-f", "rawvideo", "-"], timeout=90)
    start = order.index(AU2) * FRAME_BYTES
    picture = raw[start:start + FRAME_BYTES]
    require(len(raw) == len(order) * FRAME_BYTES and sha256(picture).hexdigest() == frame_hash, "original AU2 stock raster changed")
    pixels = FRAME_BYTES * 2 // 3
    planes = ((0, WIDTH, 16), (pixels, WIDTH // 2, 8), (pixels * 5 // 4, WIDTH // 2, 8))
    return [tuple(b"".join(picture[base + stride * (y * block + row) + x * block:
                                   base + stride * (y * block + row) + (x + 1) * block] for row in range(block))
                  for base, stride, block in planes) for x, y in ((mb % COLUMNS, mb // COLUMNS) for mb in range(LAST + 1))]


def trace_detail(raw, detail):
    intras = defaultdict(list)
    with raw.open() as stream, detail.open("x") as output:
        for line in stream:
            item = sealed.later.DETAIL.search(line)
            if item:
                tag, fields = item.groups()
                values = fields.split()
                poc = tag.startswith("HAWKEYE_NEXT_")
                require(0 <= int(values[int(poc)]) <= LAST and (not poc or values[0] == "31"), "AU2 VCL1 escaped its POC or bounds")
                if poc:
                    values[0] = "30"
                print(tag, *values, file=output)
            elif item := re.search(r"\bHAWKEYE_B_INTRA (\d+) (\w+) ([^\n]+)", line):
                address = int(item[1])
                require(address in TARGETS, "unexpected original AU2 intra trace")
                intras[address].append({"stage": item[2], "values": list(map(int, item[3].split()))})
    return intras


def inspect(rows, modes):
    intra, inter4, unsupported = [], [], []
    for row in rows:
        address = row["mb_address"]
        require(row["cabac"]["terminate"][3] == (address == LAST) and row["spatial_direct"] and row["direct_8x8_inference"] and
                not row["weighted_bipred_idc"] and row["l1_count"] == 1, f"native AU2 slice configuration changed at MB{address}")
        if row["intra"]:
            intra.append({"address": address, "coded_block_pattern": row["cbp"], "transform_8x8": row["transform_8x8"],
                          "qp": row["qp"], "cabac": row["cabac"], "modes": modes[address],
                          "stock_reconstructed_plane_sha256": row["reconstruction_plane_sha256"]})
            if not row["transform_8x8"]:
                unsupported.append({"address": address, "reason": "intra_4x4_handoff"})
            continue
        if len(row["motion_grid"]) != 16 or any((item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) != (1, 0, 65536)
                                                 for item in row["motion_grid"]):
            unsupported.append({"address": address, "reason": "reference"})
        if row["partition_8x8"] and row["subtypes"] != [[part, 1, 0, 0, 1] for part in range(4)]:
            unsupported.append({"address": address, "reason": "subpartition"})
        if row["cbp"] & 15 and not row["transform_8x8"]:
            inter4.append(address)
    require([item["address"] for item in intra] == list(TARGETS), "original AU2 VCL1 intra locations changed")
    return intra, inter4, unsupported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "reentry_oracle", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    reference_path = REENTRY / previous.REPORT
    proof = json.loads(reference_path.read_text())
    audit = json.loads(sealed.AU2_SOURCE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(digest(args.reentry_oracle / previous.REPORT) == digest(reference_path) and
            digest(args.reentry_oracle / previous.ROWS) == proof["detailed_rows_sha256"] and
            digest(args.reentry_oracle / previous.DETAIL) == proof["normalized_trace_sha256"] and
            digest(manifest_path) == audit["packet_manifest_sha256"] and digest(args.prefix) == audit["source_prefix_sha256"] and
            audit["intra_mb_addresses"][:3] == list(TARGETS) and audit["slices"][0]["last_mb"] == LAST,
            "sealed Sony AU2 reentry source or original first VCL differs")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.reentry_oracle / "src", source)
    hashes = instrument(source, proof["source_taps_sha256"])
    sealed.BASE.command(["make", "-j1"], source, args.work / "build.log")
    raw = args.work / RAW
    sealed.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                         "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    detail = args.work / DETAIL
    modes = trace_detail(raw, detail)
    ordered = sorted(range(4), key=lambda index: manifest["packets"][index]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, ordered, audit["stock_au2_i420_sha256"])
    rows = sealed.later.PICTURE.first.raster.toprow.inventory(detail, stock, {"exact_source_references": []})
    sealed.inspect(rows, detail)
    previous_rows = json.loads((args.reentry_oracle / previous.ROWS).read_text())
    require(rows[:len(previous_rows)] == previous_rows and all(modes[c["address"]] == c["modes"] for c in proof["native_intra"]),
            "complete AU2 oracle changed the sealed MB0–532 source evidence")
    intra, inter4, unsupported = inspect(rows, modes)
    rows_path = args.work / ROWS
    rows_path.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    out = args.work / REPORT
    out.write_text(json.dumps({"native_au": AU2, "first_mb": 0, "last_mb": LAST, "stock_reconstruction_matches": len(rows),
                               "sealed_reentry_source_sha256": digest(reference_path), "source_taps_sha256": hashes,
                               "detailed_rows_sha256": digest(rows_path), "normalized_trace_sha256": digest(detail),
                               "native_intra": intra, "inter4_addresses": inter4, "unsupported": unsupported,
                               "first_vcl_native_terminate": rows[-1]["cabac"]["terminate"]}, indent=2) + "\n")
    print(out)


if __name__ == "__main__":
    main()
