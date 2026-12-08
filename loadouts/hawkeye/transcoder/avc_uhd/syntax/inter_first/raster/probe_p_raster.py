#!/usr/bin/env python3
"""Trace original Sony AU3 CABAC, motion and pixels across its first row boundary."""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "row"))
from probe_p_row import SELECT, P_ROW, TYPE_TRACE, SUBPART_TRACE, SOURCE_ARCHIVE_SHA256, command, digest, instrument_toprow, replace, require


SELECTION = "sl->mb_y <= 1 && sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3"
ADDRESS = "(sl->mb_y * 240 + sl->mb_x)"
SKIP_TRACE = r"""
            if (SELECTION) {
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_P_RASTER_SKIP %d %d %d %d %d\n", ADDRESS,
                       sl->ref_cache[0][scan8[0]], sl->mv_cache[0][scan8[0]][0], sl->mv_cache[0][scan8[0]][1], sl->qscale);
            }
""".replace("SELECTION", SELECTION).replace("ADDRESS", ADDRESS)


def probe(work, archive, prefix, last_row=1, *, modify_cabac=None, allow_later_rows=False):
    sealed = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    require(digest(archive) == SOURCE_ARCHIVE_SHA256 and digest(prefix) == sealed["native_source_prefix_sha256"],
            "expected the pinned FFmpeg release and original Sony access units")
    require(1 <= last_row <= (134 if allow_later_rows else 15), "select a row in the original AU3 region")
    selection = SELECTION.replace("<= 1", f"<= {last_row}", 1)
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    sources = instrument_toprow(source)
    for filename in sources:
        path = source / "libavcodec" / filename
        text = path.read_text()
        require(SELECT in text, f"missing native CABAC instrumentation in {filename}")
        text = text.replace(SELECT, selection)
        text = text.replace("sl->poc_lsb, sl->mb_x,", f"sl->poc_lsb, {ADDRESS},")
        text = text.replace("relative_poc, sl->mb_x, plane", f"relative_poc, {ADDRESS}, plane")
        if filename == "h264_cabac.c":
            marker = "    if (MB_FIELD(sl))\n        mb_type |= MB_TYPE_INTERLACED;"
            text = replace(text, marker, TYPE_TRACE.replace(P_ROW, selection).replace("sl->mb_x, type", f"{ADDRESS}, type") + marker)
            marker = "        if(dct8x8_allowed)\n            dct8x8_allowed = get_dct8x8_allowed(h, sl);"
            text = replace(text, marker, SUBPART_TRACE.replace(P_ROW, selection).replace("sl->mb_x, i,", f"{ADDRESS}, i,") + marker)
            marker = "            decode_mb_skip(h, sl);\n"
            text = replace(text, marker, marker + SKIP_TRACE.replace(SELECTION, selection))
            if modify_cabac is not None:
                text = modify_cabac(text)
        path.write_text(text)
        sources[filename] = digest(path)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", "-j1"], source, work / "build.log")
    log = work / "p-raster-probe.log"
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
    parser.add_argument("--last-row", type=int, default=1)
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix, args.last_row))
