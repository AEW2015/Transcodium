#!/usr/bin/env python3
"""Observe exact syntax and unscaled coefficient levels for each source slice's first pair."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "reference"))
from verify_sony_first_i_picture import EOS_LINE, SOURCE_ARCHIVE_SHA256, command, digest, require


START = b"\x00\x00\x00\x01"
CABAC_HELPERS = """static int hawkeye_pair_mb(const H264Context *h, const H264SliceContext *sl)
{
    const int relative = (sl->mb_y - sl->resync_mb_y) * h->mb_width + sl->mb_x - sl->resync_mb_x;
    return sl->slice_type_nos == AV_PICTURE_TYPE_I && relative >= 0 && relative < 2;
}

static int hawkeye_level(const H264Context *h, const H264SliceContext *sl,
                         int cat, int block, int scan, int value, int scale)
{
    if (hawkeye_pair_mb(h, sl))
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_LEVEL %d %d %d %d %d\\n",
               sl->mb_y * h->mb_width + sl->mb_x, cat, block, scan, value / scale);
    return value;
}

"""
HEADER_TAP = """    if (hawkeye_pair_mb(h, sl))
        av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_HEADER %d %d %d %d %d %d %d %d %" PRIu64 "\\n",
               sl->mb_y * h->mb_width + sl->mb_x, hawkeye_type, !!IS_8x8DCT(mb_type),
               sl->qscale, sl->last_qscale_diff, cbp & 15, (cbp >> 4) & 3,
               h->chroma_pred_mode_table[mb_xy], hawkeye_modes);

"""
MODE_TAP = """            if (hawkeye_pair_mb(h, sl)) {
                for (int block = 0; block < 16; ++block) {
                    const int x = (block & 1) + ((block >> 2) & 1) * 2;
                    const int y = ((block >> 1) & 1) + ((block >> 3) & 1) * 2;
                    const unsigned mode = sl->intra4x4_pred_mode_cache[scan8[block]];
                    hawkeye_modes |= (uint64_t)mode << (4 * (4*y + x));
                }
            }
"""
END_TAP = """            if (ret >= 0 && sl->slice_type_nos == AV_PICTURE_TYPE_I) {
                const int first = sl->resync_mb_y * h->mb_width + sl->resync_mb_x;
                const int current = sl->mb_y * h->mb_width + sl->mb_x;
                if (current >= first && current < first + 2)
                    av_log(h->avctx, AV_LOG_INFO, "HAWKEYE_END %d %d %d\\n", first, current, !!eos);
            }
"""
TRACE_ROW = re.compile(r"\[h264 @ (\S+)\] HAWKEYE_(HEADER|LEVEL|END) ([0-9 -]+)\n")


def replace(text, old, new, count=1):
    require(text.count(old) == count, f"FFmpeg source changed at {old}")
    return text.replace(old, new)


def instrument(source):
    cabac_path = source / "libavcodec/h264_cabac.c"
    cabac = cabac_path.read_text()
    cabac = replace(cabac, "static av_always_inline void\ndecode_cabac_residual_internal(",
                    CABAC_HELPERS + "static av_always_inline void\ndecode_cabac_residual_internal(")
    cabac = replace(cabac, "int j= scantable[index[--coeff_count]];",
                    "int scan = index[--coeff_count]; int j = scantable[scan];")
    for term, divisor in (("get_cabac_bypass_sign( CC, -1)", "1"),
                          ("get_cabac_bypass_sign( CC, -qmul[j])", "qmul[j]"),
                          ("get_cabac_bypass_sign( CC, -coeff_abs )", "1")):
        cabac = replace(cabac, term, f"hawkeye_level(h, sl, cat, n, scan, {term}, {divisor})",
                        count=2 if "coeff_abs" in term else 1)
    cabac = replace(cabac, "    int mb_type, partition_count, cbp = 0;\n",
                    "    int mb_type, partition_count, cbp = 0, hawkeye_type = 0;\n    uint64_t hawkeye_modes = 0;\n")
    cabac = replace(cabac, "decode_intra_mb:\n", "decode_intra_mb:\n        hawkeye_type = mb_type;\n")
    cabac = replace(cabac, "            write_back_intra_pred_mode(h, sl);\n",
                    MODE_TAP + "            write_back_intra_pred_mode(h, sl);\n")
    cabac = replace(cabac, "    h->cur_pic.qscale_table[mb_xy] = sl->qscale;\n",
                    HEADER_TAP + "    h->cur_pic.qscale_table[mb_xy] = sl->qscale;\n")
    cabac_path.write_text(cabac)
    slice_path = source / "libavcodec/h264_slice.c"
    slice_path.write_text(replace(slice_path.read_text(), EOS_LINE, EOS_LINE + END_TAP))
    return {path.name: digest(path) for path in (cabac_path, slice_path)}


def build(archive, work, jobs):
    require(digest(archive) == SOURCE_ARCHIVE_SHA256, "expected pinned FFmpeg 8.0 source")
    source = work / "src"
    source.mkdir()
    command(["tar", "-xf", archive.resolve(), "--strip-components=1"], source, work / "extract.log")
    hashes = instrument(source)
    command(["./configure", "--disable-everything", "--disable-x86asm", "--disable-autodetect", "--disable-network",
             "--disable-doc", "--disable-ffplay", "--disable-ffprobe", "--enable-ffmpeg", "--enable-protocol=file",
             "--enable-decoder=h264", "--enable-encoder=wrapped_avframe", "--enable-demuxer=h264", "--enable-parser=h264",
             "--enable-muxer=null", "--enable-filter=null"], source, work / "configure.log")
    command(["make", f"-j{jobs}"], source, work / "build.log")
    return source / "ffmpeg", hashes


def trace_access_unit(ffmpeg, work, au, packet, catalog, expected):
    elementary = work / f"au-{au}.h264"
    elementary.write_bytes(packet if any(nal[0] & 31 == 7 for nal in packet.split(START)[1:] if nal)
                           else catalog + packet)
    log = work / f"au-{au}.log"
    command([ffmpeg, "-hide_banner", "-nostdin", "-v", "info", "-xerror", "-threads", "1", "-f", "h264",
             "-i", elementary, "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"], work, log)
    groups = defaultdict(list)
    for instance, kind, values in TRACE_ROW.findall(log.read_text()):
        groups[instance].append((kind, tuple(map(int, values.split()))))
    require(groups and all(groups[next(iter(groups))] == rows for rows in groups.values()),
            f"distinct or missing FFmpeg native entropy observations in AU {au}")
    header, residual, endings = {}, defaultdict(dict), {}
    for kind, values in next(iter(groups.values())):
        if kind == "HEADER":
            address, *fields = values
            require(address not in header, f"duplicate FFmpeg header at AU {au} MB {address}")
            header[address] = fields
        elif kind == "LEVEL":
            address, category, block, scan, level = values
            key = category, block, scan
            require(key not in residual[address], f"duplicate signed level in AU {au} MB {address}")
            residual[address][key] = level
        else:
            first, address, value = values
            require(address in (first, first + 1) and value == 0, "unexpected actual terminate bin in source pair")
            endings[address] = value
    require(set(header) == set(endings) == expected and set(residual) <= expected, f"incomplete AU {au} pair evidence")
    return {address: {"header": header[address], "end": endings[address],
                      "levels": [[*key, value] for key, value in sorted(residual[address].items())]}
            for address in sorted(expected)}


def reference(fixture, manifest, starts, archive, work, jobs):
    work.mkdir(mode=0o700, parents=True)
    ffmpeg, hashes = build(archive, work, jobs)
    expected = defaultdict(set)
    for row in starts:
        au, first = row["au"], row["first_mb"]
        require(first % 240 == 0, "expected the original row-aligned slice pairs")
        expected[au].update((first, first + 1))
    packets = {}
    with (fixture / manifest["payload_filename"]).open("rb") as payload:
        for au in expected:
            source = manifest["packets"][au]
            payload.seek(source["annexb_offset"])
            packet = payload.read(source["annexb_bytes"])
            require(sha256(packet).hexdigest() == source["annexb_sha256"], "native packet digest differs")
            packets[au] = packet
    rows = {}
    catalog = b""
    with ThreadPoolExecutor(max_workers=min(jobs, 4)) as pool:
        pending = {}
        for au, packet in sorted(packets.items()):
            config = [nal for nal in packet.split(START)[1:] if nal and (nal[0] & 31) in (7, 8)]
            if config:
                catalog = b"".join(START + nal for nal in config)
            require(catalog, "missing original parameter set catalog")
            pending[au] = pool.submit(trace_access_unit, ffmpeg, work, au, packet, catalog, expected[au])
        for au, observed in pending.items():
            for address, record in observed.result().items():
                rows[au, address] = record
    flattened = [{"au": au, "address": address, **record} for (au, address), record in sorted(rows.items())]
    output = work / "pair-reference.json"
    output.write_text(json.dumps({"archive_sha256": SOURCE_ARCHIVE_SHA256, "instrumented_sources_sha256": hashes,
                                  "macroblocks": flattened}, separators=(",", ":")) + "\n")
    classes = Counter((rows[row["au"], row["first_mb"] + 1]["header"][0] == 0,
                       rows[row["au"], row["first_mb"] + 1]["header"][1]) for row in starts)
    print(f"stock native first and second macroblocks {len(rows)} second classes {classes}")
    return output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("seams", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    manifest = json.loads((args.fixture / "packet_manifest.json").read_text())
    starts = json.loads(args.seams.read_text())
    print(reference(args.fixture, manifest, starts, args.archive, args.work.resolve(), args.jobs))
