#!/usr/bin/env python3
"""Trace the first three original Sony AU 3 P macroblocks and both MVD partitions."""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "next"))
from probe_next_inter import SELECT, SOURCE_ARCHIVE_SHA256, command, digest, instrument as instrument_toprow, replace, require


P_SELECTION = "sl->mb_x <= 2 && sl->mb_y == 0 && sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3"
PARTS = r"""
    if (sl->mb_x == 2 && sl->mb_y == 0 && sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3) {
        for (int i = 0; i < 2; ++i) {
            const int slot = scan8[4*i];
            av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_SPLIT_RESOLVED %d %d %d %d %d %d %d %d %d %d\n",
                   i, !!IS_8X16(mb_type), !!IS_DIR(mb_type, i, 0), sl->ref_count[0], h->ps.pps->weighted_pred,
                   sl->ref_cache[0][slot], sl->ref_list[0][0].poc, sl->mv_cache[0][slot][0], sl->mv_cache[0][slot][1],
                   !!IS_DIR(mb_type, i, 1));
        }
    }
"""


def probe(work, archive, prefix):
    previous = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    require(digest(archive) == SOURCE_ARCHIVE_SHA256 and digest(prefix) == previous["native_source_prefix_sha256"],
            "expected the pinned FFmpeg release and original Sony prefix")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    sources = instrument_toprow(source)
    for filename in sources:
        path = source / "libavcodec" / filename
        text = path.read_text()
        require(SELECT in text, f"expected the top-row tap in {filename}")
        text = text.replace(SELECT, P_SELECTION)
        if filename == "h264_cabac.c":
            marker = "    if( !IS_INTRA16x16( mb_type ) ) {\n"
            text = replace(text, marker, PARTS + marker)
        path.write_text(text)
        sources[filename] = digest(path)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", "-j1"], source, work / "build.log")
    log = work / "split-probe.log"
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
