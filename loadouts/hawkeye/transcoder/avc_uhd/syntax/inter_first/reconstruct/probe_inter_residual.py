#!/usr/bin/env python3
"""Observe original inter syntax, signed residual levels and pre-deblock pixels in FFmpeg."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from probe_sony_inter import INTER_TAP, MARKER, SOURCE_ARCHIVE_SHA256, command, digest, require


CONDITION = (
    "sl->mb_x == 0 && sl->mb_y == 0 && "
    "((sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == 30) || "
    "(sl->slice_type_nos == AV_PICTURE_TYPE_P && sl->poc_lsb == 3))"
)
HELPER = r"""
static int hawkeye_inter_level(const H264Context *h, const H264SliceContext *sl,
                              int cat, int block, int scan, int value, int scale)
{
    if (CONDITION)
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_INTER_LEVEL %d %d %d %d %d\n",
               sl->poc_lsb, cat, block, scan, value / scale);
    return value;
}
""".replace("CONDITION", CONDITION)
PIXELS = INTER_TAP[INTER_TAP.index("                for (int plane"):INTER_TAP.index("            }\n        }\n")]
RECON = (
    "\n        if (" + CONDITION + " && !PIXEL_SHIFT && !chroma422) {\n"
    "            const uint8_t *planes[3] = {dest_y, dest_cb, dest_cr};\n"
    "            const int relative_poc = sl->poc_lsb;\n"
    + PIXELS.replace("HAWKEYE_INTER_PRED", "HAWKEYE_INTER_RECON")
    + "        }\n"
)


def replace(text, old, new, count=1):
    require(text.count(old) == count, f"unexpected FFmpeg source around {old}")
    return text.replace(old, new)


def arithmetic_tap(phase, extra_format="", extra_args="", extra_condition=""):
    return (
        f"\n    if ({CONDITION}{extra_condition}) {{\n"
        "        const CABACContext *c = &sl->cabac;\n"
        "        const int bits = 8 * (c->bytestream - c->bytestream_start)"
        " + __builtin_ctz((unsigned)c->low) - CABAC_BITS;\n"
        f'        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_INTER_CABAC %d {phase} %d %d %d{extra_format}\\n",\n'
        f"               sl->poc_lsb, bits, c->range, c->low >> (CABAC_BITS + 1){extra_args});\n"
        "    }\n"
    )


def instrument(source):
    lib = source / "libavcodec"
    cabac = lib / "h264_cabac.c"
    text = cabac.read_text()
    start = "static av_always_inline void\ndecode_cabac_residual_internal("
    text = replace(text, start, HELPER + "\n" + start)
    text = replace(text, "int j= scantable[index[--coeff_count]];",
                   "int scan = index[--coeff_count]; int j = scantable[scan];")
    for term, scale in (("get_cabac_bypass_sign( CC, -1)", "1"),
                        ("get_cabac_bypass_sign( CC, -qmul[j])", "qmul[j]"),
                        ("get_cabac_bypass_sign( CC, -coeff_abs )", "1")):
        text = replace(text, term, f"hawkeye_inter_level(h, sl, cat, n, scan, {term}, {scale})",
                       count=2 if "coeff_abs" in term else 1)
    for marker, tap in (
        ("    if( !IS_INTRA16x16( mb_type ) ) {\n", arithmetic_tap("mvd")),
        ("    h->cbp_table[mb_xy] = sl->cbp = cbp;\n", arithmetic_tap("cbp", " %d", ", cbp")),
        ("    /* It would be better to do this in fill_decode_caches", arithmetic_tap("tx", " %d", ", !!IS_8x8DCT(mb_type)")),
        ("        if(IS_INTERLACED(mb_type)){\n            scan8x8", arithmetic_tap("qp", " %d %d", ", sl->qscale, sl->last_qscale_diff")),
        ("    h->cur_pic.qscale_table[mb_xy] = sl->qscale;\n", arithmetic_tap("residual")),
    ):
        text = replace(text, marker, tap + marker)
    cabac.write_text(text)

    mb = lib / "h264_mb_template.c"
    text = replace(mb.read_text(), MARKER, INTER_TAP + MARKER)
    cutoff = "    }\n}\n\n#if !SIMPLE || BITS == 8\n"
    mb.write_text(replace(text, cutoff, RECON + cutoff))

    slice_source = lib / "h264_slice.c"
    eos = "            eos = get_cabac_terminate(&sl->cabac);\n"
    slice_source.write_text(replace(slice_source.read_text(), eos, eos +
                                    arithmetic_tap("terminate", " %d", ", !!eos", " && ret >= 0")))
    return {path.name: digest(path) for path in (cabac, mb, slice_source)}


def probe(archive, fixture, work, jobs):
    require(digest(archive) == SOURCE_ARCHIVE_SHA256, "expected pinned FFmpeg source release")
    manifest = json.loads((fixture / "packet_manifest.json").read_text())
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive.resolve(), "--strip-components=1"], source, work / "extract.log")
    sources = instrument(source)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", f"-j{jobs}"], source, work / "build.log")
    prefix = work / "initial-native-access-units.h264"
    with (fixture / manifest["payload_filename"]).open("rb") as original, prefix.open("xb") as selected:
        for packet in manifest["packets"][:4]:
            original.seek(packet["annexb_offset"])
            nal = original.read(packet["annexb_bytes"])
            require(sha256(nal).hexdigest() == packet["annexb_sha256"], "native packet digest differs")
            selected.write(nal)
    log = work / "inter-residual-probe.log"
    command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    (work / "oracle-source.json").write_text(json.dumps({
        "ffmpeg_archive_sha256": SOURCE_ARCHIVE_SHA256,
        "native_prefix_sha256": digest(prefix),
        "augmented_source_sha256": sources,
    }, indent=2) + "\n")
    return log


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "archive"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    print(probe(args.archive, args.fixture, work, args.jobs))
