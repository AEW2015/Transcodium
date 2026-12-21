#!/usr/bin/env python3
"""Inventory every native AU2 VCL against the unmodified Sony reconstruction."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
FIRST = HERE.parent / "b_au2_first_vcl"
sys.path.insert(0, str(FIRST))
import probe_sony_b_au2_first_vcl as first


BASE, AU2, COLUMNS = first.sealed.BASE, first.AU2, first.COLUMNS
ADDRESS, WIDTH, FRAME_BYTES = first.ADDRESS, first.WIDTH, first.FRAME_BYTES
REPORT = "sony-b-au2-picture-source.json"
RAW = "private-au2-picture.log"
TOTAL = 32400


def instrument(source, sealed, targets):
    hashes = {}
    old_limit = f"({ADDRESS} <= {first.LAST})"
    old_modes = "(" + " || ".join(f"{ADDRESS} == {mb}" for mb in first.TARGETS) + ")"
    new_modes = "(" + " || ".join(f"{ADDRESS} == {mb}" for mb in targets) + ")"
    for name, expected in sealed.items():
        path = source / "libavcodec" / name
        text = path.read_text()
        first.require(first.digest(path) == expected and old_limit in text, f"sealed first-VCL tap differs in {name}")
        text = text.replace(old_limit, f"({ADDRESS} < {TOTAL})")
        if name == "h264_cabac.c":
            first.require(text.count(old_modes) == 4, "sealed AU2 intra-mode trace sites changed")
            text = text.replace(old_modes, new_modes)
        path.write_text(text)
        hashes[name] = first.digest(path)
    return hashes


def stock(ffmpeg, prefix, order, frame_hash):
    data = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "h264",
                                    "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-pix_fmt",
                                    "yuv420p", "-threads:v", "1", "-f", "rawvideo", "-"], timeout=90)
    start = order.index(AU2) * FRAME_BYTES
    raster = data[start:start + FRAME_BYTES]
    first.require(len(data) == len(order) * FRAME_BYTES and sha256(raster).hexdigest() == frame_hash, "original AU2 stock raster changed")
    return raster


def macroblocks(raster, start, end):
    pixels = FRAME_BYTES * 2 // 3
    planes = ((0, WIDTH, 16), (pixels, WIDTH // 2, 8), (pixels * 5 // 4, WIDTH // 2, 8))
    return [tuple(b"".join(raster[base + stride * (y * block + row) + x * block:
                                    base + stride * (y * block + row) + (x + 1) * block] for row in range(block))
                  for base, stride, block in planes) for x, y in ((mb % COLUMNS, mb // COLUMNS) for mb in range(start, end + 1))]


def split_traces(raw, work, headers, targets):
    modes, ends = defaultdict(list), {}
    details = [work / f"private-vcl-{index}-details.log" for index in range(1, 9)]
    with raw.open() as stream, ExitStack() as files:
        outputs = [files.enter_context(path.open("x")) for path in details]
        current = 0
        for line in stream:
            if event := first.sealed.later.DETAIL.search(line):
                tag, fields = event.groups()
                values = fields.split()
                tagged = tag.startswith("HAWKEYE_NEXT_")
                mb = int(values[int(tagged)])
                if mb > headers[current]["last_mb"]:
                    current += 1
                start, end = headers[current]["first_mb"], headers[current]["last_mb"]
                first.require(start <= mb <= end and (not tagged or values[0] == "31"), "AU2 detail escaped its picture position or POC")
                values[int(tagged)] = str(mb - start)
                if tagged:
                    values[0] = "30"
                print(tag, *values, file=outputs[current])
            elif handoff := re.search(r"\bHAWKEYE_B_INTRA (\d+) (\w+) ([^\n]+)", line):
                mb = int(handoff[1])
                first.require(mb in targets, f"unexpected native intra position {mb}")
                modes[mb].append({"stage": handoff[2], "values": list(map(int, handoff[3].split()))})
            elif last := re.search(r"\bHAWKEYE_B_PICTURE_END (\d+) (\d+) (\d+) (\d+) (\d+)", line):
                mb, ordinal, bits, cod_range, offset = map(int, last.groups())
                first.require(ordinal not in ends, "duplicate positive original AU2 VCL termination")
                ends[ordinal] = (mb, [bits, cod_range, offset, 1])
    first.require(current == 7 and len(ends) == 8, "incomplete original AU2 VCL trace")
    return details, modes, ends


def inventory(detail, raster, header, ordinal, modes, positive):
    start, end = header["first_mb"], header["last_mb"]
    rows = first.sealed.later.PICTURE.first.raster.toprow.inventory(detail, macroblocks(raster, start, end), {"exact_source_references": []})
    # Reuse the sealed normalization of MVD neighbors and subpartition records.
    first.sealed.inspect(rows, detail)
    intra, inter4, grid, blockers = [], [], [], []
    chroma = Counter()
    for relative, row in enumerate(rows):
        address = start + relative
        row.update(mb_address=address, mb_x=address % COLUMNS, mb_y=address // COLUMNS, source_slice=ordinal)
        first.require(row["cabac"]["terminate"][3] == (address == end) and row["spatial_direct"] and row["direct_8x8_inference"] and
                      row["l0_count"] == row["l1_count"] == 1 and row["weighted_bipred_idc"] == 0,
                      f"original AU2 VCL controls changed at MB{address}")
        chroma[row["cbp"] >> 4] += 1
        if row["intra"]:
            mode = modes[address]
            intra.append({"address": address, "coded_block_pattern": row["cbp"], "transform_8x8": row["transform_8x8"],
                          "qp": row["qp"], "cabac": row["cabac"], "modes": mode,
                          "stock_reconstructed_plane_sha256": row["reconstruction_plane_sha256"]})
            if not row["transform_8x8"]:
                blockers.append({"address": address, "syntax": "intra_4x4"})
            continue
        if len(row["motion_grid"]) != 16 or any((item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) != (1, 0, 65536)
                                                 for item in row["motion_grid"]):
            blockers.append({"address": address, "syntax": "reference_list_or_surface"})
        if row["partition_8x8"]:
            grid.append(address)
            if row["subtypes"] != [[part, 1, 0, 0, 1] for part in range(4)]:
                blockers.append({"address": address, "syntax": "subpartition"})
        if row["cbp"] & 15 and not row["transform_8x8"]:
            inter4.append(address)
    last, terminate = positive
    first.require(len(rows) == end - start + 1 and last == end and terminate == rows[-1]["cabac"]["terminate"] and
                  (terminate[0] + 7) // 8 == header["cabac_payload_bytes"], f"original AU2 VCL {ordinal} did not drain its native payload")
    record = {**header, "slice_number": ordinal, "native_terminate": terminate, "stock_compared_macroblocks": len(rows),
              "intra": intra, "chroma_pattern_counts": dict(sorted(chroma.items())), "inter4_addresses": inter4,
              "inter_8x8_grid_addresses": grid, "unsupported": blockers}
    return rows, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "first_oracle", "fixture", "headers", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    source_path = FIRST / first.REPORT
    source_proof = json.loads(source_path.read_text())
    audit = json.loads(first.sealed.AU2_SOURCE.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    first.require(first.digest(args.first_oracle / first.REPORT) == first.digest(source_path) and
                  first.digest(args.first_oracle / first.ROWS) == source_proof["detailed_rows_sha256"] and
                  first.digest(args.first_oracle / first.DETAIL) == source_proof["normalized_trace_sha256"] and
                  first.digest(manifest_path) == audit["packet_manifest_sha256"] and first.digest(args.prefix) == audit["source_prefix_sha256"],
                  "sealed original AU2 first-VCL source changed")
    headers = first.sealed.original_slices(args.headers, args.fixture, manifest)
    first.require(headers == [{key: val for key, val in item.items() if key != "stock_debug_geometry_counts"} for item in audit["slices"]],
                  "native AU2 VCL payload headers changed")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.first_oracle / "src", source)
    targets = audit["intra_mb_addresses"]
    hashes = instrument(source, source_proof["source_taps_sha256"], targets)
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    raw = args.work / RAW
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1", "-f", "h264",
                  "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    details, modes, ends = split_traces(raw, args.work, headers, targets)
    ordered = sorted(range(4), key=lambda index: manifest["packets"][index]["display_index"])
    raster = stock(args.ffmpeg, args.prefix, ordered, audit["stock_au2_i420_sha256"])
    checked = []
    for ordinal, (header, detail) in enumerate(zip(headers, details, strict=True), start=1):
        rows, record = inventory(detail, raster, header, ordinal, modes, ends[ordinal])
        path = args.work / f"private-vcl-{ordinal}-rows.json"
        path.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
        record.update(detailed_rows_sha256=first.digest(path), normalized_trace_sha256=first.digest(detail))
        if ordinal == 1:
            first.require(record["detailed_rows_sha256"] == source_proof["detailed_rows_sha256"] and
                          record["normalized_trace_sha256"] == source_proof["normalized_trace_sha256"] and
                          record["native_terminate"] == source_proof["first_vcl_native_terminate"] and
                          record["intra"] == source_proof["native_intra"], "whole-picture audit changed the sealed first VCL")
        checked.append(record)
    first.require([case["address"] for item in checked for case in item["intra"]] == targets and
                  [mb for item in checked for mb in item["inter_8x8_grid_addresses"]] == audit["inter_8x8_grid_addresses"] and
                  sum(item["stock_compared_macroblocks"] for item in checked) == TOTAL, "detailed AU2 picture census differs from stock")
    report = args.work / REPORT
    report.write_text(json.dumps({"native_au": AU2, "original_vcl_count": len(headers), "stock_compared_macroblocks": TOTAL,
                                  "source_prefix_sha256": audit["source_prefix_sha256"], "packet_manifest_sha256": audit["packet_manifest_sha256"],
                                  "stock_au2_i420_sha256": sha256(raster).hexdigest(), "prior_first_vcl_sha256": first.digest(source_path),
                                  "source_taps_sha256": hashes, "slices": checked}, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
