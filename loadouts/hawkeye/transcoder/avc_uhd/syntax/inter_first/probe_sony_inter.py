"""Capture original Sony first P/B motion vectors and stock pre-residual predictor samples."""

from hashlib import sha256
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "reference"))
from verify_sony_first_i_picture import SOURCE_ARCHIVE_SHA256, command, digest, require


HEADER = re.compile(r"\[h264 @ (\S+)\] HAWKEYE_INTER_HEADER ([0-9 -]+)\n")
PLANE = re.compile(r"\[h264 @ (\S+)\] HAWKEYE_INTER_PRED (-?\d+) (\d+) ([0-9a-f]+)\n")
MARKER = "\n        hl_decode_mb_idct_luma(h, sl, mb_type, SIMPLE, transform_bypass,\n"
INTER_TAP = """
        if (!IS_INTRA(mb_type) && !PIXEL_SHIFT && !chroma422 && sl->mb_x == 0 && sl->mb_y == 0 &&
            (sl->poc_lsb == 30 || sl->poc_lsb == 3)) {
            const int list0 = IS_DIR(mb_type, 0, 0);
            const int list1 = IS_DIR(mb_type, 0, 1);
            const int active_list = list1 && !list0;
            const int cache = scan8[0];
            const int ref = sl->ref_cache[active_list][cache];
            if ((list0 != 0) != (list1 != 0) && IS_16X16(mb_type) &&
                ref >= 0 && ref < sl->ref_count[active_list]) {
                const uint8_t *planes[3] = {dest_y, dest_cb, dest_cr};
                const int reference_poc = sl->ref_list[active_list][ref].poc;
                const int relative_poc = h->cur_pic_ptr->poc - reference_poc;
                av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_INTER_HEADER %d %d %d %d %d %d %d %d %d %d\\n",
                       relative_poc, sl->slice_type_nos, active_list, ref,
                       reference_poc, sl->mv_cache[active_list][cache][0],
                       sl->mv_cache[active_list][cache][1], sl->cbp & 63, sl->qscale, !!IS_8x8DCT(mb_type));
                for (int plane = 0; plane < 3; ++plane) {
                    const int width = plane ? 8 : 16;
                    const int stride = plane ? uvlinesize : linesize;
                    char sample[513];
                    const char hex[] = "0123456789abcdef";
                    for (int y = 0; y < width; ++y) {
                        for (int x = 0; x < width; ++x) {
                            const unsigned value = planes[plane][y * stride + x];
                            sample[2 * (y * width + x)] = hex[value >> 4];
                            sample[2 * (y * width + x) + 1] = hex[value & 15];
                        }
                    }
                    sample[2 * width * width] = 0;
                    av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_INTER_PRED %d %d %s\\n",
                           relative_poc, plane, sample);
                }
            }
        }
"""


def probe(archive, fixture, manifest, work, jobs):
    source = work / "src"
    source.mkdir()
    require(digest(archive) == SOURCE_ARCHIVE_SHA256, "expected pinned FFmpeg source release")
    command(["tar", "-xf", archive.resolve(), "--strip-components=1"], source, work / "extract.log")
    mb_template = source / "libavcodec/h264_mb_template.c"
    body = mb_template.read_text()
    require(body.count(MARKER) == 1, "expected one progressive residual entry after motion compensation")
    mb_template.write_text(body.replace(MARKER, INTER_TAP + MARKER))
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", f"-j{jobs}"], source, work / "build.log")
    prefix = work / "initial-native-access-units.h264"
    with (fixture / manifest["payload_filename"]).open("rb") as original, prefix.open("wb") as selected:
        for packet in manifest["packets"][:4]:
            original.seek(packet["annexb_offset"])
            nal = original.read(packet["annexb_bytes"])
            require(sha256(nal).hexdigest() == packet["annexb_sha256"], "native packet digest differs")
            selected.write(nal)
    log = work / "inter-probe.log"
    command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], work, log)
    text = log.read_text()
    decoded = {}
    for _, value in HEADER.findall(text):
        poc, kind, ref_list, ref_index, ref_poc, mv_x, mv_y, coded, qp, transform8 = map(int, value.split())
        fields = {"kind": kind, "ref_list": ref_list, "ref_index": ref_index, "reference_poc": 0, "ffmpeg_internal_reference_poc": ref_poc,
                  "mv_x_qpel": mv_x, "mv_y_qpel": mv_y, "coded_pattern": coded, "qp": qp, "transform8": transform8}
        require(poc not in decoded or decoded[poc] == fields, "inconsistent original motion vectors")
        decoded[poc] = fields
    samples = {}
    for _, poc, plane, hex_bytes in PLANE.findall(text):
        key, data = (int(poc), int(plane)), bytes.fromhex(hex_bytes)
        require(len(data) == (256 if key[1] == 0 else 64), "invalid 4:2:0 predictor sample count")
        require(key not in samples or samples[key] == data, "inconsistent FFmpeg sample trace")
        samples[key] = data
    require(set(decoded) == {-2, 3} and len(samples) == 6, "expected exactly the first native B and P predictor blocks")
    require(len({entry["ffmpeg_internal_reference_poc"] for entry in decoded.values()}) == 1,
            "first P and B do not share a native reference")
    return decoded, samples, digest(mb_template), digest(prefix)
