#!/usr/bin/env python3
"""Trace the complete first macroblock row of original Sony P access unit 3."""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "next"))
from probe_next_inter import SELECT, SOURCE_ARCHIVE_SHA256, command, digest, instrument as instrument_toprow, replace, require


P_ROW = "sl->mb_y == 0 && sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3"
TYPE_TRACE = r"""
    if (@P_ROW@) {
        const char *type = IS_INTRA_PCM(mb_type) ? "I_PCM" :
                           IS_INTRA16x16(mb_type) ? "I_16x16" :
                           IS_INTRA4x4(mb_type) ? "I_NxN" :
                           IS_16X16(mb_type) ? "P_L0_16x16" :
                           IS_16X8(mb_type) ? "P_L0_L0_16x8" :
                           IS_8X16(mb_type) ? "P_L0_L0_8x16" :
                           IS_8X8(mb_type) ? "P_8x8" : "unsupported";
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_ROW_TYPE %d %s\n", sl->mb_x, type);
    }
""".replace("@P_ROW@", P_ROW)
SUBPART_TRACE = r"""
        if (@P_ROW@) {
            for (int i = 0; i < 4; ++i) {
                const int type = sl->sub_mb_type[i];
                const char *shape = IS_SUB_8X8(type) ? "8x8" : IS_SUB_8X4(type) ? "8x4" :
                                    IS_SUB_4X8(type) ? "4x8" : "4x4";
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_ROW_SUBPART %d %d %s\n", sl->mb_x, i, shape);
            }
        }
""".replace("@P_ROW@", P_ROW)


def probe(work, archive, prefix):
    receipt = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    require(digest(archive) == SOURCE_ARCHIVE_SHA256 and digest(prefix) == receipt["native_source_prefix_sha256"],
            "expected original Sony Annex B and the pinned FFmpeg release")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    sources = instrument_toprow(source)
    for filename in sources:
        path = source / "libavcodec" / filename
        text = path.read_text()
        require(SELECT in text, f"expected top-row trace tap in {filename}")
        text = text.replace(SELECT, P_ROW)
        if filename == "h264_cabac.c":
            marker = "    if (MB_FIELD(sl))\n        mb_type |= MB_TYPE_INTERLACED;"
            text = replace(text, marker, TYPE_TRACE + marker)
            marker = "        if(dct8x8_allowed)\n            dct8x8_allowed = get_dct8x8_allowed(h, sl);"
            text = replace(text, marker, SUBPART_TRACE + marker)
        path.write_text(text)
        sources[filename] = digest(path)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", "-j1"], source, work / "build.log")
    log = work / "p-row-probe.log"
    command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1", "-f", "h264",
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
