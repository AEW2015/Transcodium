#!/usr/bin/env python3
"""Inventory the original Sony B AU 1 across its first raster row boundary."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_next"))
import probe_sony_b_next as toprow


BASE = toprow.toprow
WIDTH, ROW_PIXELS = 3840, 16
COLUMNS = WIDTH // ROW_PIXELS
ADDRESS = f"(sl->mb_y * {COLUMNS} + sl->mb_x)"
ORIGINAL_SELECTOR = "sl->mb_x < 240 && sl->mb_y == 0"
ROW_SELECTOR = "sl->mb_y <= 1"
SECOND_ROW = f"sl->mb_y == 1 && sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == {toprow.POC}"
FIRST_ROW = HERE.parent / "b_first_row/sony-b-first-row.json"
FIRST_INVENTORY = HERE.parent / "b_row/sony-b-first-row-inventory.json"
ORACLE_LOG = "b-raster-probe.log"
WORK_INVENTORY = "sony-b-raster-full.json"


def extend_taps(source, hashes):
    library = source / "libavcodec"
    for name, expected in list(hashes.items()):
        path = library / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected and ORIGINAL_SELECTOR in text, f"first-row oracle source changed in {name}")
        text = text.replace(ORIGINAL_SELECTOR, ROW_SELECTOR)
        text = text.replace("sl->poc_lsb, sl->mb_x,", f"sl->poc_lsb, {ADDRESS},")
        text = text.replace("relative_poc, sl->mb_x, plane", f"relative_poc, {ADDRESS}, plane")
        text = text.replace("sl->mb_x, !!IS_SKIP", f"{ADDRESS}, !!IS_SKIP")
        text = text.replace("sl->mb_x, list, subblock", f"{ADDRESS}, list, subblock")
        if name == "h264_slice.c":
            marker = "                const int flags = h->cur_pic.mb_type[mb_xy];"
            text = BASE.replace(text, marker, marker + f'''
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_RASTER_SLICE %d %d\\n", {ADDRESS}, sl->slice_num);''')
        path.write_text(text)
        hashes[name] = BASE.digest(path)

    path = library / "h264_direct.c"
    marker = "    /* ref = min(neighbors) */"
    tap = f'''
    if ({SECOND_ROW}) {{
        const int positions[4] = {{scan8[0] - 1, scan8[0] - 8, scan8[0] - 4, scan8[0] - 9}};
        for (int list = 0; list < 2; list++) {{
            for (int part = 0; part < 4; part++) {{
                const int pos = positions[part];
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_RASTER_DIRECT %d %d %d %d %d %d\\n",
                       {ADDRESS}, list, part, sl->ref_cache[list][pos],
                       sl->mv_cache[list][pos][0], sl->mv_cache[list][pos][1]);
            }}
        }}
    }}
'''
    path.write_text(BASE.replace(path.read_text(), marker, tap + marker))
    hashes[path.name] = BASE.digest(path)
    return hashes


def stock_pixels(ffmpeg, prefix, manifest):
    height = 2 * ROW_PIXELS
    decoded = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                       "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={WIDTH}:{height}:0:0",
                                       "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                       "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=40)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    frame_bytes = WIDTH * height * 3 // 2
    BASE.require(len(decoded) == frame_bytes * len(display), "stock prefix decode returned the wrong picture count")
    begin = display.index(toprow.NATIVE_AU) * frame_bytes
    frame = decoded[begin:begin + frame_bytes]
    return [tuple(b"".join(frame[base + stride * (y * size + row) + x * size:
                                 base + stride * (y * size + row) + (x + 1) * size] for row in range(size))
                  for base, stride, size in ((0, WIDTH, 16), (WIDTH * height, WIDTH // 2, 8),
                                             (WIDTH * height * 5 // 4, WIDTH // 2, 8)))
            for y in range(2) for x in range(COLUMNS)]


def summarize(work, log, stock, prefix, manifest_path, sources):
    original = json.loads(toprow.DIRECT_PROOF.read_text())
    base = json.loads(FIRST_ROW.read_text())
    rows = toprow.inventory(log, stock, original)
    BASE.require(rows[COLUMNS - 1]["cabac"]["terminate"] == base["source_checkpoints"][-1]["terminate"],
                 "raster oracle changed the sealed first-row CABAC state")
    slices, direct = {}, defaultdict(list)
    for kind, raw in re.findall(r"HAWKEYE_B_RASTER_(SLICE|DIRECT) ([^\n]+)", log.read_text()):
        address, *trace = map(int, raw.split())
        if kind == "SLICE":
            BASE.require(address not in slices and len(trace) == 1, "duplicate or malformed slice membership")
            slices[address], = trace
        else:
            list_id, part, reference, x, y = trace
            direct[address].append({"list": list_id, "neighbor": "ABCD"[part], "reference": reference, "mv_qpel": [x, y]})
    BASE.require(set(slices) == set(range(COLUMNS * 2)), "missing raster slice membership")
    for address, row in enumerate(rows):
        row["mb_address"] = address
        row["mb_x"], row["mb_y"] = address % COLUMNS, address // COLUMNS
        row["source_slice"] = slices[address]
        if direct[address]:
            BASE.require(len(direct[address]) == 8, f"invalid Direct neighborhood at MB {address}")
            row["direct_neighbors"] = direct[address]
    output = work / WORK_INVENTORY
    output.write_text(json.dumps({"native_au": toprow.NATIVE_AU, "native_prefix_sha256": BASE.digest(prefix),
                                  "packet_manifest_sha256": BASE.digest(manifest_path), "augmented_source_sha256": sources,
                                  "ffmpeg_archive_sha256": BASE.SOURCE_ARCHIVE_SHA256, "macroblocks": rows}, indent=2) + "\n")
    bottom = rows[COLUMNS:]
    checkpoints = [*range(237, 249), 303, 338, 479]
    partition_counts = Counter(f"{kind}x{part}" for row in bottom for kind, part in ((16, 16), (16, 8), (8, 16), (8, 8))
                               if row[f"partition_{kind}x{part}"])
    summary = {"native_au": toprow.NATIVE_AU, "first_row_rtl_receipt_sha256": BASE.digest(FIRST_ROW),
               "source_inventory_sha256": BASE.digest(output), "same_slice_across_boundary": slices[239] == slices[240],
               "physical_hardware": False, "stock_ffmpeg_comparison_macroblocks": len(rows),
               "second_row_partition_counts": dict(partition_counts), "second_row_skips": sum(r["skipped"] for r in bottom),
               "second_row_direct": sum(r["direct"] for r in bottom), "second_row_intra": sum(r["intra"] for r in bottom),
               "used_second_row_reference_slots": sorted({(m["list"], m["ref_idx"], m["ffmpeg_ref_poc"])
                                                           for row in bottom for m in row["motion_grid"]}),
               "raster_source_checkpoints": [{"mb_address": row["mb_address"], "mb_x": row["mb_x"], "mb_y": row["mb_y"],
                                              "source_slice": row["source_slice"], "direct": bool(row["direct"]),
                                              "skipped": bool(row["skipped"]), "cabac": row["cabac"],
                                              "coded_motion": row["coded_motion"],
                                              "direct_neighbors": row.get("direct_neighbors", []),
                                              "resolved_motion_qpel": sorted({(item["list"], item["ref_idx"], item["mv_x_qpel"],
                                                                               item["mv_y_qpel"]) for item in row["motion_grid"]})}
                                             for row in (rows[address] for address in checkpoints)]}
    receipt = work / "sony-b-raster-source.json"
    receipt.write_text(json.dumps(summary, indent=2) + "\n")
    return receipt


def probe(work, archive, prefix, manifest_path, ffmpeg, reuse):
    original = json.loads(toprow.DIRECT_PROOF.read_text())
    sealed = json.loads(FIRST_INVENTORY.read_text())
    reconstruction = json.loads((HERE.parent / "reconstruct/sony-native-inter-reconstruction.json").read_text())
    BASE.require(BASE.digest(archive) == BASE.SOURCE_ARCHIVE_SHA256 and
                 BASE.digest(prefix) == original["stock_oracle"]["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == reconstruction["packet_manifest_sha256"],
                 "expected pinned FFmpeg 8.0 and the original Sony B access unit")
    work.mkdir(mode=0o700, parents=True)
    source = work / "src"
    if reuse:
        previous = reuse / "sony-b-next-inventory.json"
        BASE.require(BASE.digest(previous) == sealed["source_inventory_sha256"], "top-row oracle build identity changed")
        shutil.copytree(reuse / "src", source)
        hashes = json.loads(previous.read_text())["augmented_source_sha256"]
    else:
        source.mkdir()
        BASE.command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
        hashes = toprow.instrument(source, COLUMNS)
    sources = extend_taps(source, hashes)
    if not reuse:
        BASE.command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
                      "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
                      "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
                      "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    BASE.command(["make", "-j1"], source, work / "build.log")
    log = work / ORACLE_LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    stock = stock_pixels(ffmpeg, prefix, json.loads(manifest_path.read_text()))
    return summarize(work, log, stock, prefix, manifest_path, sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix", "manifest"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--reuse-top-row", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(probe(args.work, args.archive, args.prefix, args.manifest, args.ffmpeg, args.reuse_top_row))
