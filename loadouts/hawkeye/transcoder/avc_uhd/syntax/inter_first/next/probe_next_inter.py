#!/usr/bin/env python3
"""Capture the first two original Sony inter macroblocks without changing decode results."""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "reconstruct"))
from probe_inter_residual import PIXELS, SOURCE_ARCHIVE_SHA256, command, digest, instrument as instrument_first, replace, require
from probe_sony_inter import MARKER


SELECT = ("sl->mb_x <= 1 && sl->mb_y == 0 && "
          "((sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == 30) || "
          "(sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3))")


def tap(phase, values="", args="", condition=""):
    return (f"\n    if ({SELECT}{condition}) {{\n"
            "        const CABACContext *c = &sl->cabac;\n"
            "        const int bits = 8 * (c->bytestream - c->bytestream_start)"
            " + __builtin_ctz((unsigned)c->low) - CABAC_BITS;\n"
            f'        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_NEXT_CABAC %d %d {phase} %d %d %d{values}\\n",\n'
            f"               sl->poc_lsb, sl->mb_x, bits, c->range, c->low >> (CABAC_BITS + 1){args});\n"
            "    }\n")


def instrument(source):
    instrument_first(source)
    lib = source / "libavcodec"
    cabac = lib / "h264_cabac.c"
    text = cabac.read_text()
    skip = "    return get_cabac_noinline( &sl->cabac, &sl->cabac_state[11+ctx] );"
    text = replace(text, skip, "    int bin = get_cabac_noinline(&sl->cabac, &sl->cabac_state[11 + ctx]);\n" +
                   tap("skip", " %d %d %d %d", ", bin, 11 + ctx, sl->cabac_state[11 + ctx] >> 1, sl->cabac_state[11 + ctx] & 1") +
                   "    return bin;")
    marker = "static int decode_cabac_mb_mvd(H264SliceContext *sl, int ctxbase, int amvd, int *mvda)"
    text = replace(text, marker, f'''static av_always_inline int hawkeye_mvd_decision(H264SliceContext *sl, int index)
{{
    int bin = get_cabac(&sl->cabac, &sl->cabac_state[index]);
    if ({SELECT})
        av_log(sl->h264->avctx, AV_LOG_INFO, "HAWKEYE_NEXT_MVD_CONTEXT %d %d %d %d %d\\n",
               sl->poc_lsb, sl->mb_x, index, sl->cabac_state[index] >> 1, sl->cabac_state[index] & 1);
    return bin;
}}

''' + marker)
    text = replace(text, "if(!get_cabac(&sl->cabac, &sl->cabac_state[ctxbase+((amvd-3)>>(INT_BIT-1))+((amvd-33)>>(INT_BIT-1))+2]))",
                   "if(!hawkeye_mvd_decision(sl, ctxbase + (amvd > 2) + (amvd > 32)))")
    text = replace(text, "mvd < 9 && get_cabac( &sl->cabac, &sl->cabac_state[ctxbase] )",
                   "mvd < 9 && hawkeye_mvd_decision(sl, ctxbase)")
    motion_marker = "    mx += mxd;\\\n"
    text = replace(text, motion_marker,
                   f'    if ({SELECT}) \\\n'
                   '        av_log(sl->h264->avctx, AV_LOG_INFO, "HAWKEYE_NEXT_MVD %d %d %d %d %d %d %d %d %d %d\\n", \\\n'
                   '               sl->poc_lsb, sl->mb_x, list, n, amvd0, amvd1, mx, my, mxd, myd); \\\n' + motion_marker)
    for marker, log in (
        ("    if (MB_FIELD(sl))\n        mb_type |= MB_TYPE_INTERLACED;", tap("type", " %d %d %d", ", !!IS_DIRECT(mb_type), !!IS_16X16(mb_type), partition_count")),
        ("    if( !IS_INTRA16x16( mb_type ) ) {\n", tap("mvd", " %d %d %d %d %d", ", sl->ref_cache[0][scan8[0]], sl->mv_cache[0][scan8[0]][0], sl->mv_cache[0][scan8[0]][1], sl->mvd_cache[0][scan8[0]][0], sl->mvd_cache[0][scan8[0]][1]")),
        ("    h->cbp_table[mb_xy] = sl->cbp = cbp;\n", tap("cbp", " %d", ", cbp")),
        ("    /* It would be better to do this in fill_decode_caches", tap("tx", " %d", ", !!IS_8x8DCT(mb_type)")),
        ("        if(IS_INTERLACED(mb_type)){\n            scan8x8", tap("qp", " %d %d", ", sl->qscale, sl->last_qscale_diff")),
        ("    h->cur_pic.qscale_table[mb_xy] = sl->qscale;\n", tap("residual", " %d", ", sl->qscale")),
    ):
        text = replace(text, marker, log + marker)
    marker = "    return value;\n}\n\nstatic av_always_inline void\ndecode_cabac_residual_internal("
    text = replace(text, marker, f'''    if ({SELECT})
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_NEXT_LEVEL %d %d %d %d %d %d\\n",
               sl->poc_lsb, sl->mb_x, cat, block, scan, value / scale);
''' + marker)
    cabac.write_text(text)

    mb = lib / "h264_mb_template.c"
    cutoff = "    }\n}\n\n#if !SIMPLE || BITS == 8\n"
    body = PIXELS.replace("HAWKEYE_INTER_PRED %d %d %s", "HAWKEYE_NEXT_STAGE %d %d %d %s")
    body = replace(body, "relative_poc, plane, sample", "relative_poc, sl->mb_x, plane, sample")
    pixels = (f"\n        if ({SELECT} && !PIXEL_SHIFT && !chroma422) {{\n"
              "            const uint8_t *planes[3] = {dest_y, dest_cb, dest_cr};\n"
              "            const int relative_poc = sl->poc_lsb;\n" + body + "        }\n")
    mb_text = replace(mb.read_text(), cutoff, pixels.replace("NEXT_STAGE", "NEXT_RECON") + cutoff)
    mb.write_text(replace(mb_text, MARKER, pixels.replace("NEXT_STAGE", "NEXT_PRED") + MARKER))
    slice_source = lib / "h264_slice.c"
    eos = "            eos = get_cabac_terminate(&sl->cabac);\n"
    slice_source.write_text(replace(slice_source.read_text(), eos, eos + tap("terminate", " %d", ", !!eos", " && ret >= 0")))
    return {path.name: digest(path) for path in (cabac, mb, slice_source)}


def probe(work, archive, prefix):
    require(digest(archive) == SOURCE_ARCHIVE_SHA256, "expected the source-pinned FFmpeg 8.0 archive")
    previous = json.loads((HERE.parent / "sony-first-inter.json").read_text())
    require(digest(prefix) == previous["native_source_prefix_sha256"], "expected the sealed first four source access units")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive, "--strip-components=1"], source, work / "extract.log")
    sources = instrument(source)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", "-j1"], source, work / "build.log")
    log = work / "next-probe.log"
    command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    output = work / "oracle-source.json"
    output.write_text(json.dumps({"ffmpeg_archive_sha256": SOURCE_ARCHIVE_SHA256, "native_prefix_sha256": digest(prefix),
                                  "augmented_source_sha256": sources}, indent=2) + "\n")
    return log


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "archive", "prefix"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    print(probe(args.work, args.archive, args.prefix))
