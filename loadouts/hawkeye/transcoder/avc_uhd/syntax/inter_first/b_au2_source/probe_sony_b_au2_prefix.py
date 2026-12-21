#!/usr/bin/env python3
"""Trace original Sony AU2 B macroblocks through the first intra handoff."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from audit_sony_b_au2 import AU2, FRAME_BYTES, HERE, INTER, WIDTH, COLUMNS, digest, require, original_slices


sys.path.insert(0, str(INTER / "b_later_vcls"))
import probe_b_later_vcls as later


BASE = later.BASE
AU1_SOURCE = later.HERE / later.INDEX
AU2_SOURCE = HERE / "sony-b-au2-source.json"
LIMIT = 291
RAW = "private-au2-prefix.log"
DETAIL = "private-au2-prefix-details.log"
ROWS = "private-au2-prefix-rows.json"
REPORT = "sony-b-au2-prefix-source.json"
POC_SELECTOR = "sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == 30"
LEGACY_ROW_SELECTOR = "(sl->mb_y >= 50)"


def instrument(source, pinned):
    hashes = {}
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        text = path.read_text()
        require(digest(path) == expected and POC_SELECTOR in text and LEGACY_ROW_SELECTOR in text,
                f"sealed AU1 source tap differs in {name}")
        text = text.replace(LEGACY_ROW_SELECTOR, f"((sl->mb_y * {COLUMNS} + sl->mb_x) <= {LIMIT})")
        text = text.replace(POC_SELECTOR, POC_SELECTOR.replace("== 30", "== 31"))
        if name == "h264_cabac.c":
            text = text.replace("sl->mb_y == 33 && sl->mb_x == 11", f"sl->mb_y == {LIMIT // COLUMNS} && sl->mb_x == {LIMIT % COLUMNS}")
            marker = "                    sl->intra4x4_pred_mode_cache[scan8[i]] = decode_cabac_mb_intra4x4_pred_mode(sl, pred);\n"
            require(text.count(marker) == 1, "missing detailed intra4 prediction instrumentation site")
            text = text.replace(marker, marker + f'''                    if (sl->poc_lsb == 31 && sl->slice_type_nos == AV_PICTURE_TYPE_B &&
                        sl->mb_y == {LIMIT // COLUMNS} && sl->mb_x == {LIMIT % COLUMNS}) {{
                        const CABACContext *c = &sl->cabac;
                        const int bits = 8 * (c->bytestream - c->bytestream_start) + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
                        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_INTRA luma4 %d %d %d %d %d %d\\n",
                               bits, c->range, c->low >> (CABAC_BITS + 1), i, pred, sl->intra4x4_pred_mode_cache[scan8[i]]);
                    }}
''')
        path.write_text(text)
        hashes[name] = digest(path)
    return hashes


def trace_detail(raw, path):
    """Adapt POC-tagged events to the unchanged AU1 trace readers."""
    emitted = Counter()
    with raw.open() as stream, path.open("x") as out:
        for line in stream:
            detail = later.DETAIL.search(line)
            if detail:
                tag, data = detail.groups()
                values = data.split()
                tagged = tag.startswith("HAWKEYE_NEXT_")
                address = int(values[int(tagged)])
                require(0 <= address <= LIMIT and (not tagged or values[0] == "31"), "AU2 detail escaped its original POC and address bounds")
                if tagged:
                    values[0] = "30"
                print(tag, *values, file=out)
                emitted[tag] += 1
            elif handoff := re.search(r"\bHAWKEYE_B_INTRA (\w+) ([^\n]+)", line):
                print("HAWKEYE_B_INTRA", *handoff.groups(), file=out)
                emitted["HAWKEYE_B_INTRA"] += 1
    require(emitted["HAWKEYE_B_NEXT_MB"] == LIMIT + 1 and emitted["HAWKEYE_NEXT_RECON"] == 3 * (LIMIT + 1),
            "incomplete original AU2 trace")
    return emitted


def stock_macroblocks(ffmpeg, prefix, order, frame_hash):
    output = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough",
                                      "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-threads:v", "1", "-f", "rawvideo", "-"], timeout=90)
    start = order.index(AU2) * FRAME_BYTES
    frame = output[start:start + FRAME_BYTES]
    require(len(output) == len(order) * FRAME_BYTES and sha256(frame).hexdigest() == frame_hash, "stock AU2 frame identity changed")
    pixels = FRAME_BYTES * 2 // 3
    planes = ((0, WIDTH, 16), (pixels, WIDTH // 2, 8), (pixels * 5 // 4, WIDTH // 2, 8))
    return [tuple(b"".join(frame[base + stride * (y * block + row) + x * block:
                                base + stride * (y * block + row) + (x + 1) * block] for row in range(block))
                  for base, stride, block in planes) for x, y in ((mb % COLUMNS, mb // COLUMNS) for mb in range(LIMIT + 1))]


def inspect(rows, detail):
    text = detail.read_text()
    for row in rows:
        mb = row["mb_x"]
        row.update(mb_address=mb, mb_x=mb % COLUMNS, mb_y=mb // COLUMNS, source_slice=1)
        row["subtypes"] = []
    for raw in re.findall(r"HAWKEYE_B_SLICE_SUB ([^\n]+)", text):
        mb, *details = map(int, raw.split())
        rows[mb]["subtypes"].append(details)
    for raw in re.findall(r"HAWKEYE_B_RASTER_DIRECT ([^\n]+)", text):
        mb, list_id, part, ref, x, y = map(int, raw.split())
        rows[mb].setdefault("direct_neighbors", []).append({"list": list_id, "neighbor": "ABCD"[part], "reference": ref, "mv_qpel": [x, y]})
    supported = []
    for row in rows:
        stops = []
        if row["intra"]:
            stops.append("intra_8x8_handoff" if row["transform_8x8"] else "intra_4x4_handoff")
        else:
            if any((item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) != (1, 0, 65536) for item in row["motion_grid"]) or len(row["motion_grid"]) != 16:
                stops.append("reference_list_or_surface")
            if row["partition_8x8"] and row["subtypes"] != [[part, 1, 0, 0, 1] for part in range(4)]:
                stops.append("coded_subpartition_type")
        if row["weighted_bipred_idc"] or row["l1_count"] != 1 or not row["spatial_direct"] or not row["direct_8x8_inference"]:
            stops.append("reference_or_direct_configuration")
        if stops:
            return supported, {"address": row["mb_address"], "reasons": stops, "coded_block_pattern": row["cbp"], "qp": row["qp"],
                               "transform_8x8": row["transform_8x8"], "cabac": row["cabac"],
                               "intra_modes": [{"stage": kind, "values": list(map(int, raw.split()))}
                                               for kind, raw in re.findall(r"HAWKEYE_B_INTRA (\w+) ([^\n]+)", text)]
                                              if row["mb_address"] == LIMIT else []}
        supported.append(row)
    return supported, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "au1_oracle", "fixture", "headers", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    original = json.loads(AU2_SOURCE.read_text())
    au1 = json.loads(AU1_SOURCE.read_text())
    manifest = args.fixture / "packet_manifest.json"
    inventory = json.loads(manifest.read_text())
    require(digest(manifest) == original["packet_manifest_sha256"] and digest(args.prefix) == original["source_prefix_sha256"] and
            original["intra_mb_addresses"][0] == LIMIT and original_slices(args.headers, args.fixture, inventory)[0] ==
            {key: value for key, value in original["slices"][0].items() if key != "stock_debug_geometry_counts"}, "AU2 source inputs changed")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.au1_oracle / "src", source)
    hashes = instrument(source, au1["source_taps"])
    BASE.command(["make", "-j1"], source, args.work / "build.log")
    raw = args.work / RAW
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", args.prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    detail = args.work / DETAIL
    events = trace_detail(raw, detail)
    order = sorted(range(4), key=lambda au: inventory["packets"][au]["display_index"])
    stock = stock_macroblocks(args.ffmpeg, args.prefix, order, original["stock_au2_i420_sha256"])
    rows = later.PICTURE.first.raster.toprow.inventory(detail, stock, {"exact_source_references": []})
    supported, boundary = inspect(rows, detail)
    require(supported and boundary and len(supported) == boundary["address"], "expected the first original AU2 support boundary")
    output = args.work / ROWS
    output.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    report = {"native_au": AU2, "source_index_sha256": digest(AU2_SOURCE), "sealed_au1_taps_sha256": digest(AU1_SOURCE),
              "source_taps_sha256": hashes, "detailed_rows_sha256": digest(output), "normalized_trace_sha256": digest(detail),
              "stock_reconstructed_macroblocks_checked": len(rows), "event_counts": dict(sorted(events.items())),
              "native_slice_start": 0, "supported_inter_prefix_macroblocks": len(supported),
              "inter4_addresses": [row["mb_address"] for row in supported if row["cbp"] & 15 and not row["transform_8x8"]],
              "first_transition": boundary}
    path = args.work / REPORT
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
