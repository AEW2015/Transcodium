#!/usr/bin/env python3
"""Observe the reference and motion resolved by original Sony B spatial Direct."""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "next"))
from probe_next_inter import SOURCE_ARCHIVE_SHA256, command, digest, instrument as instrument_toprow, replace, require


DIRECT_TRACE = r"""
    if (sl->mb_x <= 1 && sl->mb_y == 0 && sl->poc_lsb == 30 && sl->slice_type_nos == AV_PICTURE_TYPE_B) {
        const H264Ref *colocated = &sl->ref_list[1][0];
        av_log(h->avctx, AV_LOG_INFO,
               "HAWKEYE_B_RESOLVED %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\n",
               sl->mb_x, !!IS_DIRECT(mb_type), !!IS_16X16(mb_type), sl->direct_spatial_mv_pred,
               h->ps.pps->weighted_bipred_idc, sl->ref_count[0], sl->ref_count[1],
               !!IS_INTRA(colocated->parent->mb_type[mb_xy]), !!IS_DIR(mb_type, 0, 0), !!IS_DIR(mb_type, 0, 1),
               sl->ref_cache[0][scan8[0]], sl->ref_cache[1][scan8[0]], colocated->poc,
               sl->mv_cache[1][scan8[0]][0], sl->mv_cache[1][scan8[0]][1], h->ps.sps->direct_8x8_inference_flag);
    }
"""


def probe(work, archive, prefix):
    previous = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    require(digest(archive) == SOURCE_ARCHIVE_SHA256 and digest(prefix) == previous["native_source_prefix_sha256"],
            "expected the pinned FFmpeg release and original prefix")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    sources = instrument_toprow(source)
    cabac = source / "libavcodec/h264_cabac.c"
    marker = "    if( !IS_INTRA16x16( mb_type ) ) {\n"
    cabac.write_text(replace(cabac.read_text(), marker, DIRECT_TRACE + marker))
    sources[cabac.name] = digest(cabac)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", "-j1"], source, work / "build.log")
    log = work / "direct-probe.log"
    command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    (work / "oracle-source.json").write_text(json.dumps({
        "ffmpeg_archive_sha256": SOURCE_ARCHIVE_SHA256, "native_prefix_sha256": digest(prefix),
        "augmented_source_sha256": sources,
    }, indent=2) + "\n")
    return log


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix))
