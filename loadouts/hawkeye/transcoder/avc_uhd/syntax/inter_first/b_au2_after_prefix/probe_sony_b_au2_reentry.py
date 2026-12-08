#!/usr/bin/env python3
"""Trace the original AU2 first VCL through its second intra and following inter block."""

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
PREFIX = HERE.parent / "b_au2_source"
sys.path.insert(0, str(PREFIX))
import probe_sony_b_au2_prefix as sealed
from audit_sony_b_au2 import AU2, COLUMNS, FRAME_BYTES, WIDTH, digest, require


TARGETS = (291, 531)
LAST = 532
ROWS = "private-au2-reentry-rows.json"
DETAIL = "private-au2-reentry-details.log"
REPORT = "sony-b-au2-reentry-source.json"
RAW = "private-au2-reentry.log"
ADDRESS = f"(sl->mb_y * {COLUMNS} + sl->mb_x)"


def instrument(source, pinned):
    result = {}
    old = f"({ADDRESS} <= {TARGETS[0]})"
    new = f"({ADDRESS} <= {LAST})"
    for name, checksum in pinned.items():
        path = source / "libavcodec" / name
        text = path.read_text()
        require(digest(path) == checksum and old in text, f"sealed AU2 source tap differs in {name}")
        text = text.replace(old, new)
        if name == "h264_cabac.c":
            target = f"sl->mb_y == {TARGETS[0] // COLUMNS} && sl->mb_x == {TARGETS[0] % COLUMNS}"
            require(text.count(target) == 4, "sealed AU2 intra mode hooks changed")
            text = text.replace(target, "(" + " || ".join(f"{ADDRESS} == {mb}" for mb in TARGETS) + ")")
            text, edits = re.subn(r'(av_log\(h->avctx, AV_LOG_INFO, "HAWKEYE_B_INTRA )(\w+ .*?",\n)(\s*)',
                                  lambda match: f"{match[1]}%d {match[2]}{match[3]}{ADDRESS}, ", text)
            require(edits == 4, "missing source intra address hooks")
        path.write_text(text)
        result[name] = digest(path)
    return result


def stock_macroblocks(ffmpeg, prefix, order, frame_hash):
    raw = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                   "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo",
                                   "-pix_fmt", "yuv420p", "-threads:v", "1", "-f", "rawvideo", "-"], timeout=90)
    begin = order.index(AU2) * FRAME_BYTES
    picture = raw[begin:begin + FRAME_BYTES]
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
                require(0 <= int(values[int(poc)]) <= LAST and (not poc or values[0] == "31"), "detail escaped native AU2 bounds")
                if poc:
                    values[0] = "30"
                print(tag, *values, file=output)
            elif item := re.search(r"\bHAWKEYE_B_INTRA (\d+) (\w+) ([^\n]+)", line):
                address = int(item[1])
                require(address in TARGETS, "unexpected intra trace address")
                intras[address].append({"stage": item[2], "values": list(map(int, item[3].split()))})
    return intras


def inspect(rows, intras):
    intra = []
    inter4 = []
    for row in rows:
        address = row["mb_address"]
        require(row["cabac"]["terminate"][3] == 0 and row["spatial_direct"] and row["direct_8x8_inference"] and
                not row["weighted_bipred_idc"] and row["l1_count"] == 1, f"native AU2 slice configuration changed at MB{address}")
        if row["intra"]:
            intra.append({"address": address, "coded_block_pattern": row["cbp"], "transform_8x8": row["transform_8x8"],
                          "qp": row["qp"], "cabac": row["cabac"], "modes": intras[address],
                          "stock_reconstructed_plane_sha256": row["reconstruction_plane_sha256"]})
            continue
        require(len(row["motion_grid"]) == 16 and all((item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) == (1, 0, 65536)
                                                     for item in row["motion_grid"]) and
                (not row["partition_8x8"] or row["subtypes"] == [[part, 1, 0, 0, 1] for part in range(4)]),
                f"first new native AU2 reference or partition at MB{address}")
        if row["cbp"] & 15 and not row["transform_8x8"]:
            inter4.append(address)
    require([item["address"] for item in intra] == list(TARGETS), "original native AU2 intra locations changed")
    return intra, inter4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "prefix_oracle", "fixture", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    source_receipt = PREFIX / sealed.REPORT
    proof = json.loads(source_receipt.read_text())
    audit = json.loads(sealed.AU2_SOURCE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(digest(args.prefix_oracle / sealed.REPORT) == digest(source_receipt) and
            digest(args.prefix_oracle / sealed.ROWS) == proof["detailed_rows_sha256"] and
            digest(args.prefix_oracle / sealed.DETAIL) == proof["normalized_trace_sha256"] and
            digest(manifest_path) == audit["packet_manifest_sha256"] and digest(args.prefix) == audit["source_prefix_sha256"] and
            audit["intra_mb_addresses"][:2] == list(TARGETS), "original AU2 fixtures or sealed prefix changed")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.prefix_oracle / "src", source)
    hashes = instrument(source, proof["source_taps_sha256"])
    sealed.BASE.command(["make", "-j1"], source, args.work / "build.log")
    raw = args.work / RAW
    sealed.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                         "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    detail = args.work / DETAIL
    modes = trace_detail(raw, detail)
    ordered = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, ordered, audit["stock_au2_i420_sha256"])
    rows = sealed.later.PICTURE.first.raster.toprow.inventory(detail, stock, {"exact_source_references": []})
    sealed.inspect(rows, detail)
    original = json.loads((args.prefix_oracle / sealed.ROWS).read_text())
    require(rows[:len(original)] == original and modes[TARGETS[0]] == proof["first_transition"]["intra_modes"],
            "the extended native AU2 trace changed the sealed prefix")
    cases, inter4 = inspect(rows, modes)
    rows_path = args.work / ROWS
    rows_path.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    result = {"native_au": AU2, "first_mb": 0, "last_mb": LAST, "stock_reconstruction_matches": len(rows),
              "sealed_prefix_source_sha256": digest(source_receipt), "source_taps_sha256": hashes,
              "detailed_rows_sha256": digest(rows_path), "normalized_trace_sha256": digest(detail),
              "native_intra": cases, "inter4_addresses": inter4}
    path = args.work / REPORT
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
