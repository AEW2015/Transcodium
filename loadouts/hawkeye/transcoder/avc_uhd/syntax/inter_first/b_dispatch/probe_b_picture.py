#!/usr/bin/env python3
"""Audit all eight original Sony B AU 1 slices and trace the second VCL slice."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_slice"))
import probe_b_slice as first
import test_sony_b_slice as first_rtl


BASE, COLUMNS, WIDTH = first.BASE, first.COLUMNS, first.WIDTH
NATIVE_AU = first.raster.toprow.NATIVE_AU
POC = first.raster.toprow.POC
ROW_COUNT = 135
START_2, END_2 = 3840, 7920
SOURCE_1 = HERE.parent / "b_slice/sony-b-slice-source.json"
RTL_1 = HERE.parent / "b_slice/sony-b-slice.json"
ORACLE_LOG = "b-picture-probe.log"
SOURCE_FULL = "sony-b-native-slice-2-full.json"
SOURCE_PICTURE = "sony-b-picture-source.json"
PICTURE = f"sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == {POC}"
DETAIL = f"(sl->mb_y >= {START_2 // COLUMNS} && sl->mb_y < {END_2 // COLUMNS})"
STEPS = ("16x16", "16x8", "8x16", "8x8")


def picture_headers(headers, fixture, manifest):
    packets = re.split(r"(?m)^\[trace_headers @ [^\]]+\] Packet: \d+ bytes[^\n]*\n", headers.read_text())[1:]
    sections = re.split(r"\[trace_headers @ [^\]]+\] Slice Header\n", packets[NATIVE_AU])[1:]
    _, qp_base, _, _ = first_rtl.BASE.trace_sources(headers)
    starts = first.source_slice_starts(headers)
    BASE.require(len(sections) == len(starts) == 8, "expected eight original Sony B VCL NALs")
    result = []
    for index, (start, body) in enumerate(zip(starts, sections, strict=True)):
        fields = re.findall(r"(?m)^\[trace_headers @ [^\]]+\]\s+(\d+)\s+(\w+)\s+[01]+ = (-?\d+)", body)
        values = {name: int(value) for _, name, value in fields}
        alignment = [int(bit) for bit, name, value in fields if name == "cabac_alignment_one_bit" and value == "1"]
        alignment_end = alignment[-1] + 1 if alignment else 0
        end = starts[index + 1] if index + 1 < len(starts) else COLUMNS * ROW_COUNT
        BASE.require((values["first_mb_in_slice"], values["slice_type"], values["pic_parameter_set_id"],
                      values["pic_order_cnt_lsb"], values["cabac_init_idc"], values["disable_deblocking_filter_idc"],
                      values["direct_spatial_mv_pred_flag"], values["num_ref_idx_l1_active_minus1"]) == (start, 6, 3, POC, 0, 1, 1, 0)
                     and alignment_end > 8 and alignment_end % 8 == 0 and start % COLUMNS == end % COLUMNS == 0,
                     f"unexpected original B slice metadata at MB {start}")
        native = first_rtl.BASE.row.original_nal(fixture, manifest, {"au": NATIVE_AU, "first_mb": start})
        # trace_headers counts the eight-bit NAL header, which original_nal removes.
        offset = alignment_end // 8 - 1
        rbsp_payload = native[offset:]
        result.append({"slice_index": index, "first_mb": start, "last_mb": end - 1, "macroblocks": end - start,
                       "picture_first_mb_y": start // COLUMNS, "slice_qp_y": qp_base[3] + values["slice_qp_delta"],
                       "cabac_init_idc": values["cabac_init_idc"], "raw_slice_type": values["slice_type"],
                       "cabac_rbsp_byte_offset": offset, "rbsp_bytes": len(native), "rbsp_sha256": sha256(native).hexdigest(),
                       "initial_cabac_offset": int.from_bytes(rbsp_payload[:2], "big") >> 7,
                       "cabac_rbsp_payload_sha256": sha256(rbsp_payload).hexdigest()})
    return result


def extend_taps(source, pinned):
    hashes = {}
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        text = path.read_text()
        BASE.require(BASE.digest(path) == expected, f"sealed first-slice decoder tap changed: {name}")
        condition = f"sl->mb_y > 0 && sl->mb_y < {first.ROW_COUNT}" if name == "h264_direct.c" else f"sl->mb_y < {first.ROW_COUNT}"
        BASE.require(condition in text, f"missing first-slice tap in {name}")
        text = text.replace(condition, DETAIL)
        text = text.replace(first.raster.ADDRESS, f"({first.raster.ADDRESS} - {START_2})")
        if name == "h264_slice.c":
            marker = "            eos = get_cabac_terminate(&sl->cabac);\n"
            audit = r'''
            if (ret >= 0 && (SELECT_B)) {
                const int mb_xy = sl->mb_xy;
                const int flags = h->cur_pic.mb_type[mb_xy];
                const int is_grid = !!IS_8X8(flags);
                unsigned directions[2] = {0, 0};
                unsigned l1_outside = 0, unsupported_subtypes = 0;
                for (int sub = 0; sub < 16 && !IS_INTRA(flags); sub++) {
                    const int part = IS_16X8(flags) ? sub >> 3 : IS_8X16(flags) ? (sub >> 2) & 1 : 0;
                    const int part_flags = is_grid ? sl->sub_mb_type[sub >> 2] : flags;
                    const int pos = scan8[sub];
                    for (int list = 0; list < 2; list++) {
                        const int ref = sl->ref_cache[list][pos];
                        if (IS_DIR(part_flags, part, list) && ref >= 0 && ref < sl->ref_count[list]) {
                            directions[list]++;
                            if (list == 1 && (ref != 0 || sl->ref_list[list][ref].poc != 65536))
                                l1_outside++;
                        }
                    }
                }
                if (is_grid) {
                    for (int part = 0; part < 4; part++) {
                        const unsigned sub_flags = sl->sub_mb_type[part];
                        unsupported_subtypes += !IS_16X16(sub_flags) || IS_DIRECT(sub_flags) ||
                                                IS_DIR(sub_flags, 0, 0) || !IS_DIR(sub_flags, 0, 1);
                    }
                }
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_PICTURE_MB %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\n",
                       ADDRESS, sl->slice_num, !!IS_SKIP(flags), !!IS_DIRECT(flags), !!IS_INTRA(flags),
                       !!IS_16X16(flags), !!IS_16X8(flags), !!IS_8X16(flags), is_grid,
                       h->cbp_table[mb_xy] & 63, !!IS_8x8DCT(flags), sl->qscale,
                       h->ps.pps->weighted_bipred_idc, directions[0], directions[1], l1_outside, unsupported_subtypes,
                       sl->direct_spatial_mv_pred && h->ps.sps->direct_8x8_inference_flag);
            }
'''.replace("SELECT_B", PICTURE).replace("ADDRESS", first.raster.ADDRESS)
            terminal = r'''
            if (eos && ret >= 0 && (SELECT_B)) {
                const CABACContext *c = &sl->cabac;
                const int bits = 8 * (c->bytestream - c->bytestream_start)
                                 + __builtin_ctz((unsigned)c->low) - CABAC_BITS;
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_PICTURE_END %d %d %d %d %d\n",
                       ADDRESS, sl->slice_num, bits, c->range, c->low >> (CABAC_BITS + 1));
            }
'''.replace("SELECT_B", PICTURE).replace("ADDRESS", first.raster.ADDRESS)
            text = BASE.replace(text, marker, audit + marker + terminal)
        path.write_text(text)
        hashes[name] = BASE.digest(path)
    return hashes


def stock_slice_two(ffmpeg, prefix, manifest):
    first_y = START_2 // COLUMNS * 16
    height = (END_2 - START_2) // COLUMNS * 16
    picture = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                       "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={WIDTH}:{height}:0:{first_y}",
                                       "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                       "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=60)
    display = sorted(range(4), key=lambda index: manifest["packets"][index]["display_index"])
    size = WIDTH * height * 3 // 2
    BASE.require(len(picture) == size * len(display), "stock FFmpeg did not return four original camera pictures")
    begin = display.index(NATIVE_AU) * size
    yuv = picture[begin:begin + size]
    return [tuple(b"".join(yuv[offset + pitch * (row * block + i) + col * block:
                               offset + pitch * (row * block + i) + (col + 1) * block] for i in range(block))
                  for offset, pitch, block in ((0, WIDTH, 16), (WIDTH * height, WIDTH // 2, 8),
                                                (WIDTH * height * 5 // 4, WIDTH // 2, 8)))
            for row in range(height // 16) for col in range(COLUMNS)]


def unsupported(record):
    _, _, _, direct, intra, whole, horizontal, vertical, grid, cbp, tx, _, weighting, l0, l1, l1_outside, subtypes, spatial = record
    issues = []
    if weighting:
        issues.append("weighted B prediction")
    if intra:
        issues.append("intra macroblock in the B slice")
    elif l0 or l1 != 16 or l1_outside:
        issues.append("motion outside the single L1 reference")
    if not intra and whole + horizontal + vertical + grid != 1:
        issues.append("unrecognized inter partition geometry")
    if direct and (not whole or not spatial):
        issues.append("Direct geometry or inference outside the verified 16x16 path")
    if subtypes:
        issues.append("8x8 subpartition other than coded L1 8x8")
    if cbp & 15 and not tx:
        issues.append("coded 4x4 luma residual")
    return issues


def boundary(record, issues):
    address, ordinal, _, _, intra, _, _, _, _, cbp, tx, qp, *_ = record
    return {"address": address, "slice_number": ordinal, "picture_mb_x": address % COLUMNS, "picture_mb_y": address // COLUMNS,
            "issues": issues, "intra_8x8": bool(intra and tx), "coded_block_pattern": cbp, "transform_8x8": bool(tx), "qp": qp}


def audit(slices, log):
    text = log.read_text()
    records = [list(map(int, raw.split())) for raw in re.findall(r"HAWKEYE_B_PICTURE_MB ([^\n]+)", text)]
    ends = {address: [ordinal, bits, range_, offset] for address, ordinal, bits, range_, offset in
            (map(int, raw.split()) for raw in re.findall(r"HAWKEYE_B_PICTURE_END ([^\n]+)", text))}
    BASE.require([row[0] for row in records] == list(range(COLUMNS * ROW_COUNT)) and
                 set(ends) == {item["last_mb"] for item in slices}, "original B picture is missing raster addresses or native ends")
    for item in slices:
        begin, end = item["first_mb"], item["last_mb"]
        rows = records[begin:end + 1]
        ordinal = item["slice_index"] + 1
        BASE.require(all(row[1] == ordinal for row in rows) and ends[end][0] == ordinal,
                     f"original slice membership changed at MB {begin}")
        issues = [(row, found) for row in rows if (found := unsupported(row))]
        counts = Counter(name for _, names in issues for name in names)
        first_by_reason = {}
        for row, names in issues:
            for reason in names:
                first_by_reason.setdefault(reason, boundary(row, names))
        partitions = {shape: sum(row[index] for row in rows) for index, shape in enumerate(STEPS, start=5)}
        item.update({"native_terminate": [*ends[end][1:], 1], "spatial_direct": sum(row[3] for row in rows),
                     "skips": sum(row[2] for row in rows), "intra": sum(row[4] for row in rows), "partition_counts": partitions,
                     "l0_motion_macroblocks": sum(bool(row[13]) for row in rows), "l1_other_reference_macroblocks": sum(bool(row[15]) for row in rows),
                     "weighted_macroblocks": sum(bool(row[12]) for row in rows), "unsupported_counts": dict(counts),
                     "first_unsupported": boundary(*issues[0]) if issues else None, "first_by_reason": first_by_reason})
    return slices


def second_trace(log, stock):
    rows = first.raster.toprow.inventory(log, stock, {"exact_source_references": []})
    details = defaultdict(dict)
    for match in re.finditer(r"HAWKEYE_B_(?:RASTER_(SLICE|DIRECT)|SLICE_(SUB)) ([^\n]+)", log.read_text()):
        kind = match[1] or match[2]
        relative, *trace = map(int, match[3].split())
        details[relative].setdefault(kind, []).append(trace)
    for relative, row in enumerate(rows):
        address = START_2 + relative
        detail = details[relative]
        BASE.require(detail["SLICE"] == [[2]], "slice two detailed coordinates changed")
        row.update({"mb_address": address, "mb_x": address % COLUMNS, "mb_y": address // COLUMNS,
                    "source_slice": 2, "subtypes": detail.get("SUB", [])})
        if "DIRECT" in detail:
            row["direct_neighbors"] = [{"list": list_id, "neighbor": "ABCD"[part], "reference": ref, "mv_qpel": [x, y]}
                                       for list_id, part, ref, x, y in detail["DIRECT"]]
    return rows


def probe(work, first_slice_oracle, fixture, headers, prefix, ffmpeg):
    inventory = first_slice_oracle / first.WORK_INVENTORY
    source_receipt = json.loads(SOURCE_1.read_text())
    BASE.require(BASE.digest(inventory) == source_receipt["source_inventory_sha256"], "sealed first-slice source identity changed")
    previous = json.loads(inventory.read_text())
    manifest_path = fixture / "packet_manifest.json"
    BASE.require(BASE.digest(prefix) == previous["native_prefix_sha256"] and BASE.digest(manifest_path) == previous["packet_manifest_sha256"],
                 "expected original Sony transport bytes")
    manifest = json.loads(manifest_path.read_text())
    slices = picture_headers(headers, fixture, manifest)
    work.mkdir(mode=0o700, parents=True)
    source = work / "src"
    shutil.copytree(first_slice_oracle / "src", source)
    hashes = extend_taps(source, previous["source_taps"])
    BASE.command(["make", "-j1"], source, work / "build.log")
    log = work / ORACLE_LOG
    BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                  "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    audit(slices, log)
    BASE.require(slices[0]["native_terminate"] == source_receipt["first_slice_terminate"], "first slice terminator changed")
    stock = stock_slice_two(ffmpeg, prefix, manifest)
    rows = second_trace(log, stock)
    details = work / SOURCE_FULL
    details.write_text(json.dumps({"macroblocks": rows}, separators=(",", ":")) + "\n")
    output = work / SOURCE_PICTURE
    output.write_text(json.dumps({"native_au": NATIVE_AU, "native_prefix_sha256": BASE.digest(prefix),
                                  "packet_manifest_sha256": BASE.digest(manifest_path), "previous_rtl_sha256": BASE.digest(RTL_1),
                                  "original_macroblocks": COLUMNS * ROW_COUNT, "source_taps": hashes,
                                  "second_slice_inventory_sha256": BASE.digest(details),
                                  "earliest_unsupported": next((item["first_unsupported"] for item in slices if item["first_unsupported"]), None),
                                  "slices": slices}, indent=2) + "\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "first_slice_oracle", "fixture", "headers", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    print(probe(args.work, args.first_slice_oracle, args.fixture, args.headers, args.prefix, args.ffmpeg))
