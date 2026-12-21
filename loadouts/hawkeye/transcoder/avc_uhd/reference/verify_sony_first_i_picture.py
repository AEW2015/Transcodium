#!/usr/bin/env python3
"""Independently observe real CABAC end bins and transform sizes in Sony AU 0."""

import argparse
from collections import Counter, defaultdict
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "syntax/slice"))
from test_sony_i_slice_scheduler import FIELD, SECTION, SONY_SHA256, parse_headers


SOURCE_ARCHIVE_SHA256 = "b2751fccb6cc4c77708113cd78b561059b6fa904b24162fa0be2d60273d27b8e"
GEOMETRY = (3840, 2160)
TRACE_ROW = re.compile(r"\[h264 @ (\S+)\] HAWKEYE_I_MB (\d+) (\d+) (\d+) (\d+) (\d+)")
EOS_LINE = "            eos = get_cabac_terminate(&sl->cabac);\n"
LOG_MACROBLOCK = """            if (ret >= 0 && sl->slice_type_nos == AV_PICTURE_TYPE_I) {
                const unsigned mb_type = h->cur_pic.mb_type[sl->mb_xy];
                const int size = IS_INTRA16x16(mb_type) ? 16 :
                    IS_8x8DCT(mb_type) ? 8 : IS_INTRA4x4(mb_type) ? 4 : 0;
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_I_MB %d %d %d %d %d\\n",
                       sl->mb_y * h->mb_width + sl->mb_x,
                       sl->resync_mb_y * h->mb_width + sl->resync_mb_x,
                       size, !!eos, sl->deblocking_filter);
            }
"""


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def command(args, cwd, log):
    with log.open("wb") as output:
        subprocess.run(args, cwd=cwd, stdout=output, stderr=subprocess.STDOUT, timeout=300, check=True)


def build(archive, work, jobs):
    require(digest(archive) == SOURCE_ARCHIVE_SHA256, "expected the pinned FFmpeg 8.0 release archive")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    slice_decoder = source / "libavcodec/h264_slice.c"
    contents = slice_decoder.read_text()
    require(contents.count(EOS_LINE) == 1, "expected exactly one CABAC slice end decode site")
    slice_decoder.write_text(contents.replace(EOS_LINE, EOS_LINE + LOG_MACROBLOCK))
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=rawvideo", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=rawvideo", "--enable-filter=null"], source, work / "configure.log")
    command(["make", f"-j{jobs}"], source, work / "build.log")
    return source / "ffmpeg", slice_decoder


def decode(ffmpeg, access_unit, destination, work, log):
    command([ffmpeg, "-hide_banner", "-nostdin", "-y", "-v", "info", "-xerror", "-threads", "1",
             "-f", "h264", "-i", access_unit, "-map", "0:v:0", "-frames:v", "1", "-c:v", "rawvideo",
             "-pix_fmt", "yuv420p", "-f", "rawvideo", destination], work, log)
    require(destination.stat().st_size == GEOMETRY[0] * GEOMETRY[1] * 3 // 2, "expected one complete UHD I420 picture")
    return digest(destination)


def first_picture_trace(path, slices):
    groups = defaultdict(list)
    for match in TRACE_ROW.finditer(path.read_text()):
        groups[match[1]].append(tuple(map(int, match.groups()[1:])))
    width, height = (dimension // 16 for dimension in GEOMETRY)
    picture_size = width * height
    require(groups and all([row[0] for row in rows] == list(range(picture_size)) for rows in groups.values()),
            "expected complete raster coverage from every FFmpeg decoder instance")
    rows = next(iter(groups.values()))
    require(all(instance == rows for instance in groups.values()), "FFmpeg decoder instances disagreed on CABAC evidence")
    boundaries = [row[0] for row in slices] + [picture_size]
    require(boundaries[0] == 0 and boundaries == sorted(set(boundaries)) and {row[1] for row in slices} == {2},
            "AU 0 must be the original monotonic eight-slice I picture")
    results = []
    for first, end in zip(boundaries[:-1], boundaries[1:], strict=True):
        evidence = rows[first:end]
        counts = Counter(row[2] for row in evidence)
        require(set(counts) <= {4, 8, 16}, "unexpected non-intra or PCM coded macroblock")
        require(all(row[1] == first and row[4] == 0 for row in evidence), "slice origin or deblocking differs")
        require([row[0] for row in evidence if row[3]] == [end - 1], "actual CABAC end differs from slice range")
        results.append({"first_mb": first, "actual_end_mb": end - 1, "macroblocks": len(evidence),
                        "intra4": counts[4], "intra8": counts[8], "intra16": counts[16]})
    return results, {"intra4": sum(row["intra4"] for row in results),
                     "intra8": sum(row["intra8"] for row in results),
                     "intra16": sum(row["intra16"] for row in results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="new private work directory")
    parser.add_argument("clip", type=Path, help="original Sony MP4")
    parser.add_argument("fixture", type=Path, help="prepared native source directory")
    parser.add_argument("headers", type=Path, help="source FFmpeg trace_headers log")
    parser.add_argument("ffmpeg_source_archive", type=Path, help="pinned FFmpeg 8.0 release source archive")
    parser.add_argument("--ffmpeg", default="ffmpeg", help="unmodified stock decoder")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    require(manifest["source_sha256"] == SONY_SHA256 == digest(args.clip), "expected the original Sony camera clip")
    header_trace = args.headers.read_text()
    headers = parse_headers(header_trace, manifest)
    sections = SECTION.split(header_trace)
    idcs = [dict(FIELD.findall(body))["disable_deblocking_filter_idc"]
            for kind, body in zip(sections[1::2], sections[2::2], strict=True) if kind == "Slice Header"]
    require(len(idcs) == 3480 and set(idcs) == {"1"}, "expected disabled deblocking in all original slice headers")
    packet = manifest["packets"][0]
    with (args.fixture / manifest["payload_filename"]).open("rb") as payload:
        payload.seek(packet["annexb_offset"])
        access_unit = payload.read(packet["annexb_bytes"])
    require(sha256(access_unit).hexdigest() == packet["annexb_sha256"], "prepared AU 0 differs from manifest")
    source = work / "au0.h264"
    source.write_bytes(access_unit)
    ffmpeg, decoder = build(args.ffmpeg_source_archive.resolve(), work, args.jobs)
    stock = Path(shutil.which(args.ffmpeg) or args.ffmpeg).resolve()
    traced_hash = decode(ffmpeg, source, work / "traced.i420", work, work / "entropy.log")
    stock_hash = decode(stock, source, work / "stock.i420", work, work / "stock.log")
    require(stock_hash == traced_hash, "instrumentation affected the decoded I420 picture")
    slices, counts = first_picture_trace(work / "entropy.log", headers[0])
    receipt = {
        "scope": "Independent FFmpeg decode and actual CABAC end bins for the native first Sony I picture",
        "decoder_is_rtl": False, "physical_hardware": False, "source_sha256": SONY_SHA256,
        "packet_manifest_sha256": digest(manifest_path), "trace_headers_sha256": digest(args.headers),
        "ffmpeg_source_archive_sha256": SOURCE_ARCHIVE_SHA256, "instrumented_decoder_source_sha256": digest(decoder),
        "stock_ffmpeg_sha256": digest(stock), "native_access_unit": 0, "native_pts": packet["pts"],
        "annexb_sha256": packet["annexb_sha256"], "width": GEOMETRY[0], "height": GEOMETRY[1],
        "stock_and_instrumented_i420_sha256": stock_hash,
        "stock_and_instrumented_i420_bytes": (work / "stock.i420").stat().st_size, "deblocking_disabled_source_slices": len(idcs),
        "actual_end_bins_one": len(slices), "actual_end_bins_zero": sum(row["macroblocks"] for row in slices) - len(slices),
        "macroblock_types": counts, "slices": slices,
    }
    result = work / "sony-first-i-picture.json"
    result.write_text(json.dumps(receipt, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
