#!/usr/bin/env python3
"""Find the first unsupported syntax in the original first Sony B slice."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
RASTER = HERE.parent / "b_raster"
sys.path.insert(0, str(RASTER))
import probe_b_raster as raster


BASE, COLUMNS, WIDTH = raster.BASE, raster.COLUMNS, raster.WIDTH
ROW_COUNT = 16
BLOCK_COUNT = COLUMNS * ROW_COUNT
KNOWN_SOURCE = RASTER / "sony-b-raster-source.json"
KNOWN_RTL = RASTER / "sony-b-raster.json"
ORACLE_LOG = "b-slice-probe.log"
WORK_INVENTORY = "sony-b-slice-full.json"


def extend_taps(source, previous):
    library = source / "libavcodec"
    hashes = {}
    for name, expected in previous.items():
        path = library / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected, f"sealed two-row oracle source changed: {name}")
        if name == "h264_direct.c":
            text = BASE.replace(text, raster.SECOND_ROW,
                                raster.SECOND_ROW.replace("sl->mb_y == 1", f"sl->mb_y > 0 && sl->mb_y < {ROW_COUNT}"))
        else:
            BASE.require(raster.ROW_SELECTOR in text, f"missing two-row limit in {name}")
            text = text.replace(raster.ROW_SELECTOR, f"sl->mb_y < {ROW_COUNT}")
        if name == "h264_slice.c":
            marker = "                if (!IS_INTRA(flags)) {"
            # FFmpeg uses the 16x16 flag for an unsplit 8x8 subpartition.
            subtype = f'''
                if (IS_8X8(flags)) {{
                    for (int part = 0; part < 4; part++) {{
                        unsigned sub_flags = sl->sub_mb_type[part];
                        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_SLICE_SUB %d %d %d %d %d %d\\n",
                               {raster.ADDRESS}, part, !!IS_16X16(sub_flags), !!IS_DIRECT(sub_flags),
                               !!IS_DIR(sub_flags, 0, 0), !!IS_DIR(sub_flags, 0, 1));
                    }}
                }}
'''
            text = BASE.replace(text, marker, subtype + marker)
        path.write_text(text)
        hashes[name] = BASE.digest(path)
    return hashes


def source_slice_starts(headers):
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", headers.read_text())[1:]
    slice_fields = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[raster.toprow.NATIVE_AU])[1:]
    starts = []
    for header in slice_fields:
        first_mb = re.search(r"\sfirst_mb_in_slice\s+[01]+ = (\d+)", header)
        poc = re.search(r"\spic_order_cnt_lsb\s+[01]+ = (\d+)", header)
        BASE.require(first_mb and poc and int(poc[1]) == raster.toprow.POC, "unexpected original B header order")
        starts.append(int(first_mb[1]))
    BASE.require(len(starts) >= 2 and starts[:2] == [0, BLOCK_COUNT], "first Sony B slice bounds changed")
    return starts


def stock_pixels(ffmpeg, prefix, manifest, row_count):
    height = row_count * raster.ROW_PIXELS
    decoded = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                      "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={WIDTH}:{height}:0:0",
                                      "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                      "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=60)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    frame_bytes = WIDTH * height * 3 // 2
    BASE.require(len(decoded) == frame_bytes * len(display), "unexpected number of stock B decode frames")
    begin = display.index(raster.toprow.NATIVE_AU) * frame_bytes
    frame = decoded[begin:begin + frame_bytes]
    return [tuple(b"".join(frame[base + stride * (y * size + row) + x * size:
                                 base + stride * (y * size + row) + (x + 1) * size] for row in range(size))
                  for base, stride, size in ((0, WIDTH, 16), (WIDTH * height, WIDTH // 2, 8),
                                             (WIDTH * height * 5 // 4, WIDTH // 2, 8)))
            for y in range(row_count) for x in range(COLUMNS)]


def unsupported(row):
    issues = []
    motion = row["motion_grid"]
    if row["weighted_bipred_idc"]:
        issues.append("weighted B prediction")
    if row["intra"]:
        issues.append("intra macroblock in a B slice")
    elif len(motion) != 16 or {item["subblock"] for item in motion} != set(range(16)) or any(
            (item["list"], item["ref_idx"], item["ffmpeg_ref_poc"]) != (1, 0, 65536) for item in motion):
        issues.append("motion outside the single L1 reference")
    if row["cbp"] & 15 and not row["transform_8x8"]:
        issues.append("coded 4x4 luma residual")
    if not row["intra"] and sum(row[f"partition_{shape}"] for shape in ("16x16", "16x8", "8x16", "8x8")) != 1:
        issues.append("unrecognized inter partition geometry")
    if row["direct"] and (not row["spatial_direct"] or not row["direct_8x8_inference"] or not row["partition_16x16"]):
        issues.append("Direct geometry or inference mode outside verified 16x16")
    if row["partition_8x8"] and row["subtypes"] != [[index, 1, 0, 0, 1] for index in range(4)]:
        issues.append("8x8 subpartition other than four coded L1 8x8 subtypes")
    return issues


def collect(log, stock, previous):
    prior = json.loads(raster.toprow.DIRECT_PROOF.read_text())
    rows = raster.toprow.inventory(log, stock, prior)
    values = {"SLICE": defaultdict(list), "DIRECT": defaultdict(list), "SUB": defaultdict(list)}
    for match in re.finditer(r"HAWKEYE_B_(?:RASTER_(SLICE|DIRECT)|SLICE_(SUB)) ([^\n]+)", log.read_text()):
        kind = match[1] or match[2]
        address, *trace = map(int, match[3].split())
        values[kind][address].append(trace)
    BASE.require(set(values["SLICE"]) == set(range(BLOCK_COUNT)), "source log does not contain every first-slice macroblock")
    for address, row in enumerate(rows):
        row["mb_address"], row["mb_x"], row["mb_y"] = address, address % COLUMNS, address // COLUMNS
        [row["source_slice"]], = values["SLICE"][address]
        if values["DIRECT"][address]:
            row["direct_neighbors"] = [{"list": list_id, "neighbor": "ABCD"[part], "reference": reference, "mv_qpel": [x, y]}
                                       for list_id, part, reference, x, y in values["DIRECT"][address]]
        if address < len(previous):
            BASE.require(row == previous[address], f"sealed two-row oracle changed at MB {address}")
        row["subtypes"] = values["SUB"][address]
        BASE.require(row["source_slice"] == rows[0]["source_slice"] and
                     row["cabac"]["terminate"][3] == int(address == BLOCK_COUNT - 1),
                     f"unexpected original slice membership or terminate bin at MB {address}")
    return rows


def save(work, rows, hashes, source_path, prefix, manifest, starts):
    full = work / WORK_INVENTORY
    full.write_text(json.dumps({"native_au": raster.toprow.NATIVE_AU, "native_prefix_sha256": BASE.digest(prefix),
                                "packet_manifest_sha256": BASE.digest(manifest), "source_taps": hashes,
                                "base_two_row_inventory_sha256": BASE.digest(source_path), "macroblocks": rows},
                               separators=(",", ":")) + "\n")
    failures = [(row["mb_address"], issues) for row in rows if (issues := unsupported(row))]
    first = failures[0] if failures else None
    counts = Counter(issue for _, issues in failures for issue in issues)
    partitions = Counter(shape for row in rows for shape in ("16x16", "16x8", "8x16", "8x8") if row[f"partition_{shape}"])
    boundary = None
    if first:
        address, issues = first
        row = rows[address]
        boundary = {"address": address, "mb_x": row["mb_x"], "mb_y": row["mb_y"], "issues": issues,
                    "previous_terminate": rows[address - 1]["cabac"]["terminate"] if address else [],
                    "first_unsupported_cabac": row["cabac"], "coded_block_pattern": row["cbp"],
                    "prediction_plane_sha256": row["prediction_plane_sha256"],
                    "reconstruction_plane_sha256": row["reconstruction_plane_sha256"]}
    receipt = work / "sony-b-slice-source.json"
    receipt.write_text(json.dumps({"native_au": raster.toprow.NATIVE_AU, "visible_h264_macroblocks_per_row": COLUMNS,
                                  "original_slice_start_addresses": starts, "first_slice_macroblocks": len(rows),
                                  "stock_ffmpeg_compared_macroblocks": len(rows), "first_slice_terminate": rows[-1]["cabac"]["terminate"],
                                  "source_inventory_sha256": BASE.digest(full), "two_row_rtl_receipt_sha256": BASE.digest(KNOWN_RTL),
                                  "supported_contiguous_prefix_macroblocks": first[0] if first else len(rows),
                                  "first_unsupported": boundary, "unsupported_reason_counts": dict(counts),
                                  "partition_counts": dict(partitions), "spatial_direct_macroblocks": sum(row["direct"] for row in rows),
                                  "skipped_macroblocks": sum(row["skipped"] for row in rows),
                                  "chroma_only_residual_macroblocks": sum(bool(row["cbp"] and not (row["cbp"] & 15)) for row in rows),
                                  "coded_8x8_macroblock_addresses": [row["mb_address"] for row in rows if row["partition_8x8"]],
                                  "unique_motion_reference_slots": sorted({(m["list"], m["ref_idx"], m["ffmpeg_ref_poc"])
                                                                           for row in rows for m in row["motion_grid"]})},
                                 indent=2) + "\n")
    return receipt


def probe(work, raster_oracle, prefix, manifest, headers, ffmpeg):
    source_path = raster_oracle / raster.WORK_INVENTORY
    known = json.loads(KNOWN_SOURCE.read_text())
    BASE.require(BASE.digest(source_path) == known["source_inventory_sha256"], "expected the sealed original two-row oracle")
    previous = json.loads(source_path.read_text())
    BASE.require(BASE.digest(prefix) == previous["native_prefix_sha256"] and
                 BASE.digest(manifest) == previous["packet_manifest_sha256"], "expected the original camera access units")
    starts = source_slice_starts(headers)
    work.mkdir(mode=0o700, parents=True)
    source = work / "src"
    shutil.copytree(raster_oracle / "src", source)
    hashes = extend_taps(source, previous["augmented_source_sha256"])
    BASE.command(["make", "-j1"], source, work / "build.log")
    log = work / ORACLE_LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    stock = stock_pixels(ffmpeg, prefix, json.loads(manifest.read_text()), ROW_COUNT)
    rows = collect(log, stock, previous["macroblocks"])
    return save(work, rows, hashes, source_path, prefix, manifest, starts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "raster_oracle", "prefix", "manifest", "headers"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    print(probe(args.work, args.raster_oracle, args.prefix, args.manifest, args.headers, args.ffmpeg))
