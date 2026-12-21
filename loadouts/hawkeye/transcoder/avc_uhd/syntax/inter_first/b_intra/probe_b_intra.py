#!/usr/bin/env python3
"""Trace the original I_8x8 macroblock and its neighboring B inter blocks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
DISPATCH = HERE.parent / "b_dispatch"
sys.path.insert(0, str(DISPATCH))
import probe_b_picture as picture


BASE, FRAME_WIDTH, COLUMNS = picture.BASE, picture.WIDTH, picture.COLUMNS
START = picture.END_2
TARGET = START + 11
COUNT = 32
DETAIL = f"(sl->mb_y == {START // COLUMNS} && sl->mb_x < {COUNT})"
SOURCE = DISPATCH / picture.SOURCE_PICTURE
STOCK_LOG = "b-third-slice-probe.log"
FULL = "sony-b-intra-source-full.json"
RECEIPT = "sony-b-intra-source.json"


def trace_modes(text):
    selector = f"{picture.PICTURE} && sl->mb_y == {START // COLUMNS} && sl->mb_x == {TARGET % COLUMNS}"
    for marker, tag, args in (
        ("                mb_type |= MB_TYPE_8x8DCT;\n", "transform",
         ("sl->neighbor_transform_size", "sl->top_samples_available", "sl->left_samples_available",
          "sl->topleft_samples_available", "sl->topright_samples_available")),
        ("                    fill_rectangle(&sl->intra4x4_pred_mode_cache[scan8[i]], 2, 2, 8, mode, 1);\n", "luma",
         ("i / 4", "pred", "mode")),
        ("            sl->chroma_pred_mode = pred_mode;\n", "chroma",
         ("h->chroma_pred_mode_table[mb_xy]", "pred_mode")),
    ):
        fmt = " ".join(["%d"] * (3 + len(args)))
        extra = f'''
        if ({selector}) {{
            const CABACContext *c = &sl->cabac;
            const int bits = 8 * (c->bytestream - c->bytestream_start) + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
            av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_INTRA {tag} {fmt}\\n",
                   bits, c->range, c->low >> (CABAC_BITS + 1), {", ".join(args)});
        }}
'''
        text = BASE.replace(text, marker, marker + extra)
    return text


def instrument(source, pinned):
    hashes = {}
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and picture.DETAIL in text, f"sealed B picture probe changed: {name}")
        text = text.replace(picture.DETAIL, DETAIL)
        text = text.replace(f"({picture.first.raster.ADDRESS} - {picture.START_2})", f"({picture.first.raster.ADDRESS} - {START})")
        if name == "h264_cabac.c":
            text = trace_modes(text)
        path.write_text(text)
        hashes[name] = BASE.digest(path)
    return hashes


def stock_prefix(ffmpeg, prefix, manifest):
    width, y = COUNT * 16, (START // COLUMNS) * 16
    output = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={width}:16:0:{y}",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=60)
    display = sorted(range(4), key=lambda index: manifest["packets"][index]["display_index"])
    size = width * 24
    BASE.require(len(output) == len(display) * size, "stock B decoder returned an unexpected picture count")
    start = display.index(picture.NATIVE_AU) * size
    region = output[start:start + size]
    return [tuple(b"".join(region[base + row * stride + x * block:base + row * stride + (x + 1) * block]
                           for row in range(block))
                  for base, stride, block in ((0, width, 16), (16 * width, width // 2, 8), (20 * width, width // 2, 8)))
            for x in range(COUNT)]


def source_rows(log, stock):
    rows = picture.first.raster.toprow.inventory(log, stock, {"exact_source_references": []})
    text = log.read_text()
    for row in rows:
        row.update({"mb_address": START + row["mb_x"], "mb_y": START // COLUMNS, "source_slice": 3})
    for raw in re.findall(r"HAWKEYE_B_RASTER_DIRECT ([^\n]+)", text):
        relative, list_id, neighbor, ref, x, y = map(int, raw.split())
        rows[relative].setdefault("direct_neighbors", []).append(
            {"list": list_id, "neighbor": "ABCD"[neighbor], "reference": ref, "mv_qpel": [x, y]})
    trace = [(tag, list(map(int, raw.split()))) for tag, raw in re.findall(r"HAWKEYE_B_INTRA (\w+) ([^\n]+)", text)]
    BASE.require([tag for tag, _ in trace] == ["transform", *["luma"] * 4, "chroma"], "native B intra trace differs")
    transform, *luma, chroma = [fields for _, fields in trace]
    source = rows[TARGET - START]
    BASE.require([row["mb_address"] for row in rows if row["intra"]] == [TARGET] and
                 source["cbp"] == 31 and source["transform_8x8"] == 1 and source["qp"] == 21,
                 "expected the audited B I_8x8 handoff")
    return rows, {"address": TARGET, "transform": transform, "luma": luma, "chroma": chroma,
                  "cabac": source["cabac"], "reconstruction_plane_sha256": source["reconstruction_plane_sha256"]}


def probe(work, previous, fixture, headers, prefix, ffmpeg):
    audit = json.loads(SOURCE.read_text())
    manifest_path = fixture / "packet_manifest.json"
    BASE.require(BASE.digest(prefix) == audit["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == audit["packet_manifest_sha256"] and
                 audit["earliest_unsupported"]["address"] == TARGET, "expected the sealed Sony B picture")
    manifest = json.loads(manifest_path.read_text())
    identity = picture.picture_headers(headers, fixture, manifest)[2]
    BASE.require(all(audit["slices"][2][key] == value for key, value in identity.items()),
                 "expected the original third B slice header")
    work.mkdir(mode=0o700, parents=True)
    source = work / "src"
    shutil.copytree(previous / "src", source)
    hashes = instrument(source, audit["source_taps"])
    BASE.command(["make", "-j1"], source, work / "build.log")
    log = work / STOCK_LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    stock = stock_prefix(ffmpeg, prefix, manifest)
    rows, intra = source_rows(log, stock)
    full = work / FULL
    full.write_text(json.dumps({"rows": rows, "intra": intra}, separators=(",", ":")) + "\n")
    receipt = work / RECEIPT
    receipt.write_text(json.dumps({"original_access_unit": picture.NATIVE_AU, "third_native_vcl": identity,
                                   "source_taps": hashes, "source_prefix_sha256": BASE.digest(prefix),
                                   "source_inventory_sha256": BASE.digest(full), "source_audit_sha256": BASE.digest(SOURCE),
                                   "stock_decoder_matched_macroblocks": len(rows), "intra": intra}, indent=2) + "\n")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "previous", "fixture", "headers", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    print(probe(args.work, args.previous, args.fixture, args.headers, args.prefix, args.ffmpeg))
