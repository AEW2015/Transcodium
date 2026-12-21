#!/usr/bin/env python3
"""Inventory original Sony B AU 1 beyond the two verified macroblocks."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "next"))
import probe_next_inter as toprow


POC = 30
NATIVE_AU = 1
DIRECT_PROOF = HERE.parent / "direct/sony-b-spatial-direct.json"
FIELDS = ("skipped", "direct", "intra", "partition_16x16", "partition_16x8", "partition_8x16", "partition_8x8",
          "cbp", "transform_8x8", "qp", "qp_delta", "spatial_direct", "l0_count", "l1_count", "weighted_bipred_idc",
          "direct_8x8_inference")
MOTION_FIELDS = ("list", "subblock", "neighbor_abs_x", "neighbor_abs_y", "predict_x_qpel", "predict_y_qpel",
                 "mvd_x_qpel", "mvd_y_qpel")


def instrument(source, blocks):
    selector = (f"sl->mb_x < {blocks} && sl->mb_y == 0 && "
                f"sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == {POC}")
    previous = toprow.SELECT
    toprow.SELECT = selector
    try:
        hashes = toprow.instrument(source)
    finally:
        toprow.SELECT = previous

    path = source / "libavcodec/h264_slice.c"
    marker = "            eos = get_cabac_terminate(&sl->cabac);\n"
    extra = r'''
            if (ret >= 0 && (SELECT_B)) {
                const int mb_xy = sl->mb_xy;
                const int flags = h->cur_pic.mb_type[mb_xy];
                av_log(h->avctx, AV_LOG_INFO,
                       "HAWKEYE_B_NEXT_MB %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\n",
                       sl->mb_x, !!IS_SKIP(flags), !!IS_DIRECT(flags), !!IS_INTRA(flags),
                       !!IS_16X16(flags), !!IS_16X8(flags), !!IS_8X16(flags), !!IS_8X8(flags),
                       h->cbp_table[mb_xy] & 63, !!IS_8x8DCT(flags), h->cur_pic.qscale_table[mb_xy],
                       sl->last_qscale_diff, sl->direct_spatial_mv_pred, sl->ref_count[0], sl->ref_count[1],
                       h->ps.pps->weighted_bipred_idc, h->ps.sps->direct_8x8_inference_flag);
                if (!IS_INTRA(flags)) {
                    for (int list = 0; list < 2; list++) {
                        for (int subblock = 0; subblock < 16; subblock++) {
                            const int part = IS_16X8(flags) ? subblock >> 3 : IS_8X16(flags) ? (subblock >> 2) & 1 : 0;
                            const int part_flags = IS_8X8(flags) ? sl->sub_mb_type[subblock >> 2] : flags;
                            const int pos = scan8[subblock];
                            const int ref = sl->ref_cache[list][pos];
                            if (IS_DIR(part_flags, part, list) && ref >= 0 && ref < sl->ref_count[list]) {
                                const H264Ref *slot = &sl->ref_list[list][ref];
                                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_B_NEXT_GRID %d %d %d %d %d %d %d\n",
                                       sl->mb_x, list, subblock, ref, slot->poc,
                                       sl->mv_cache[list][pos][0], sl->mv_cache[list][pos][1]);
                            }
                        }
                    }
                }
            }
'''.replace("SELECT_B", selector)
    path.write_text(toprow.replace(path.read_text(), marker, extra + marker))
    hashes[path.name] = toprow.digest(path)
    return hashes


def decode_stock(ffmpeg, prefix, manifest, blocks):
    width = blocks * 16
    decoded = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
                                       "-f", "h264", "-i", prefix, "-map", "0:v:0", "-vf", f"crop={width}:16:0:0",
                                       "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
                                       "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], timeout=40)
    display = sorted(range(4), key=lambda au: manifest["packets"][au]["display_index"])
    frame_bytes = width * 24
    toprow.require(len(decoded) == frame_bytes * len(display), "stock prefix decode returned the wrong picture count")
    begin = display.index(NATIVE_AU) * frame_bytes
    frame = decoded[begin:begin + frame_bytes]
    return [tuple(b"".join(frame[base + stride * row + x * size:base + stride * row + (x + 1) * size]
                            for row in range(size)) for base, stride, size in
                  ((0, width, 16), (width * 16, width // 2, 8), (width * 20, width // 2, 8)))
            for x in range(blocks)]


def inventory(log, stock, original):
    macros, grid, histories, events, pixels, levels, commits = {}, defaultdict(list), defaultdict(dict), \
        defaultdict(list), defaultdict(dict), defaultdict(set), defaultdict(list)
    table = re.compile(r"HAWKEYE_(B_NEXT_MB|B_NEXT_GRID|NEXT_CABAC|NEXT_MVD|NEXT_MVD_CONTEXT|NEXT_LEVEL|NEXT_PRED|NEXT_RECON) ([^\n]+)")
    for kind, raw in table.findall(log.read_text()):
        fields = raw.split()
        if kind in ("B_NEXT_MB", "B_NEXT_GRID"):
            x, *values = map(int, fields)
            if kind == "B_NEXT_MB":
                macros[x] = dict(zip(FIELDS, values, strict=True))
            else:
                grid[x].append(dict(zip(("list", "subblock", "ref_idx", "ffmpeg_ref_poc", "mv_x_qpel", "mv_y_qpel"),
                                        values, strict=True)))
            continue
        poc, x = map(int, fields[:2])
        if poc != POC:
            continue
        if kind == "NEXT_CABAC":
            histories[x][fields[2]] = list(map(int, fields[3:]))
        elif kind == "NEXT_MVD":
            events[x].append(dict(zip(MOTION_FIELDS, map(int, fields[2:]), strict=True)))
        elif kind == "NEXT_MVD_CONTEXT":
            commits[x].append(list(map(int, fields[2:])))
        elif kind == "NEXT_LEVEL":
            levels[x].add(tuple(map(int, fields[2:])))
        else:
            pixels[x][kind, int(fields[2])] = bytes.fromhex(fields[3])

    toprow.require(sorted(macros) == list(range(len(stock))), "source inventory omitted macroblocks")
    observations = []
    for x, recon in enumerate(stock):
        observed = pixels[x]
        toprow.require(tuple(observed["NEXT_RECON", p] for p in range(3)) == recon,
                       f"instrumented reconstruction differs from unmodified FFmpeg at MB {x}")
        if x < len(original["exact_source_references"]):
            sealed = original["exact_source_references"][x]
            toprow.require(histories[x] == sealed["stock_cabac_checkpoints"] and
                           commits[x] == sealed["stock_mvd_context_commits"], f"the verified Direct checkpoint changed at MB {x}")
            motion = sealed["stock_resolved_motion"]
            toprow.require(len(grid[x]) == 16 and all(
                record["list"] == 1 and record["ref_idx"] == motion["l1_reference_index"] and
                record["ffmpeg_ref_poc"] == motion["ffmpeg_reference_poc"] and
                record["mv_x_qpel"] == motion["mv_x_qpel"] and record["mv_y_qpel"] == motion["mv_y_qpel"]
                for record in grid[x]), f"the verified L1 motion changed at MB {x}")
        prediction_sha = [sha256(observed["NEXT_PRED", p]).hexdigest() for p in range(3)
                          if ("NEXT_PRED", p) in observed and not macros[x]["intra"]]
        recon_sha = [sha256(plane).hexdigest() for plane in recon]
        toprow.require(len(prediction_sha) in (0, 3) and "terminate" in histories[x], f"incomplete B macroblock {x} trace")
        observations.append({"mb_x": x, **macros[x], "cabac": histories[x], "motion_grid": grid[x],
                             "coded_motion": events[x], "mvd_context_updates": commits[x],
                             "nonzero_levels": len(levels[x]), "prediction_plane_sha256": prediction_sha,
                             "reconstruction_plane_sha256": recon_sha})
    return observations


def measure(work, prefix, manifest_path, ffmpeg, blocks, hashes):
    original = json.loads(DIRECT_PROOF.read_text())
    sealed = json.loads((HERE.parent / "reconstruct/sony-native-inter-reconstruction.json").read_text())
    toprow.require(toprow.digest(prefix) == original["stock_oracle"]["native_prefix_sha256"] and
                   toprow.digest(manifest_path) == sealed["packet_manifest_sha256"], "expected the sealed original camera prefix")
    manifest = json.loads(manifest_path.read_text())
    source = work / "src"
    log = work / "b-next-probe.log"
    toprow.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
                    "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    stock = decode_stock(ffmpeg, prefix, manifest, blocks)
    observed = inventory(log, stock, original)
    output = work / "sony-b-next-inventory.json"
    output.write_text(json.dumps({"scope": "original Sony B AU 1 source and stock FFmpeg comparison", "native_au": NATIVE_AU,
                                  "physical_hardware": False, "native_prefix_sha256": toprow.digest(prefix),
                                  "packet_manifest_sha256": toprow.digest(manifest_path),
                                  "ffmpeg_archive_sha256": toprow.SOURCE_ARCHIVE_SHA256,
                                  "verified_two_block_receipt_sha256": toprow.digest(DIRECT_PROOF),
                                  "augmented_source_sha256": hashes, "macroblocks": observed}, indent=2) + "\n")
    print(output)


def probe(work, archive, prefix, manifest_path, ffmpeg, blocks):
    toprow.require(toprow.digest(archive) == toprow.SOURCE_ARCHIVE_SHA256, "expected the pinned FFmpeg 8.0 archive")
    work.mkdir(mode=0o700, parents=True)
    source = work / "src"
    source.mkdir()
    toprow.command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    hashes = instrument(source, blocks)
    toprow.command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
                    "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
                    "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
                    "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    toprow.command(["make", "-j1"], source, work / "build.log")
    measure(work, prefix, manifest_path, ffmpeg, blocks, hashes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("work", "archive", "prefix", "manifest"):
        parser.add_argument(argument, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--blocks", type=int, default=12)
    args = parser.parse_args()
    if not 3 <= args.blocks <= 240:
        parser.error("select between 3 macroblocks and one UHD top row")
    probe(args.work, args.archive, args.prefix, args.manifest, args.ffmpeg, args.blocks)
