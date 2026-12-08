#!/usr/bin/env python3
"""Trace actual AU4/AU5 MB0 samples and the first Direct block's AU3 inputs."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
AUDIT = HERE.parent / "b_two_reference_source"
sys.path.insert(0, str(AUDIT))
import audit_sony_b_two_reference as audit

SOURCE = AUDIT / "sony-b-au4-au5-two-reference-source.json"
DIRECT = {4: 1, 5: 7}
RAW = "private-native-au4-au5-mb0.log"
DETAIL = "private-au4-au5-mb0-details.json"
REPORT = "sony-b-au4-au5-mb0-source.json"
NEXT = re.compile(r"\bHAWKEYE_NEXT_(CABAC|PRED|RECON|MVD_CONTEXT|MVD|LEVEL) (\d+) (\d+) ([^\n]+)")
DIRECT_TAG = re.compile(r"\bHAWKEYE_B_(COLOCATED|RASTER_DIRECT) (\d+) (\d+) ([^\n]+)")


def colocated_tap(condition):
    return f'''    if (sl->slice_type_nos == AV_PICTURE_TYPE_B && {condition}) {{
        const H264Picture *col = sl->ref_list[1][0].parent;
        const int kind = col->mb_type[mb_xy];
        const int base = h->mb2b_xy[mb_xy];
        for (int part = 0; part < 4; ++part) {{
            const int offset = 3 * (part & 1) + 3 * (part >> 1) * h->b_stride;
            const int16_t *fwd = col->motion_val[0][base + offset];
            const int16_t *back = col->motion_val[1][base + offset];
            av_log(h->avctx, AV_LOG_INFO,
                   "HAWKEYE_B_COLOCATED %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d\\n",
                   sl->poc_lsb, {audit.au2.ADDRESS}, part, sl->ref_list[1][0].poc,
                   !!IS_INTRA(kind), !!IS_16X16(kind), !!IS_16X8(kind), !!IS_8X16(kind), !!IS_8X8(kind), !!col->long_ref,
                   col->ref_index[0][4 * mb_xy + part], fwd[0], fwd[1],
                   col->ref_index[1][4 * mb_xy + part], back[0], back[1]);
        }}
    }}
'''


def instrument(root, pinned):
    hashes = {}
    address = audit.au2.ADDRESS
    original = f"({address} < {audit.au2.TOTAL})"
    condition = f"((sl->poc_lsb == 1 && {address} <= 1) || (sl->poc_lsb == 2 && {address} <= 7))"
    original_b = "sl->slice_type_nos == AV_PICTURE_TYPE_B && sl->poc_lsb == 31"
    for name, checksum in pinned.items():
        path = root / "libavcodec" / name
        text = path.read_text()
        audit.require(audit.digest(path) == checksum, f"sealed two-reference oracle differs in {name}")
        if name in ("h264_mb_template.c", "h264_direct.c"):
            marker = f"({original} && {original_b}"
            audit.require(marker in text, f"sealed original B selector differs in {name}")
            text = text.replace(marker, f"({condition} && sl->slice_type_nos == AV_PICTURE_TYPE_B")
        else:
            audit.require(original in text, f"sealed original B address bound differs in {name}")
            text = text.replace(original, condition)
        if name == "h264_direct.c":
            text, changed = re.subn(r'("HAWKEYE_B_RASTER_DIRECT )([^"\n]+",\n\s*)', r"\g<1>%d \g<2>sl->poc_lsb, ", text)
            marker = "    /* ref = min(neighbors) */\n"
            audit.require(changed == 1 and text.count(marker) == 1, "stock spatial-Direct trace site changed")
            text = text.replace(marker, colocated_tap(condition) + marker)
        path.write_text(text)
        hashes[name] = audit.digest(path)
    return hashes


def details(raw):
    records = {au: defaultdict(lambda: defaultdict(list)) for au in audit.AUS}
    with raw.open() as stream:
        for line in stream:
            if match := NEXT.search(line):
                kind, poc, mb, data = match.groups()
                if int(poc) in audit.NATIVE_POC:
                    fields = data.split()
                    values = [fields[0], *map(int, fields[1:])] if kind == "CABAC" else (
                        [int(fields[0]), fields[1]] if kind in ("PRED", "RECON") else list(map(int, fields)))
                    records[audit.NATIVE_POC[int(poc)]][int(mb)][kind].append(values)
            elif match := audit.REFERENCE_TAG.search(line):
                kind, poc, data = match.groups()
                if kind != "PICTURE_END":
                    mb, *value = map(int, data.split())
                    records[audit.NATIVE_POC[int(poc)]][mb][kind].append(value)
            elif match := DIRECT_TAG.search(line):
                kind, poc, mb, data = match.groups()
                records[audit.NATIVE_POC[int(poc)]][int(mb)][kind].append(list(map(int, data.split())))
    return records


def stock(ffmpeg, prefix, inventory, reference):
    data = subprocess.check_output([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "h264",
                                    "-i", prefix, "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-pix_fmt", "yuv420p",
                                    "-threads:v", "1", "-f", "rawvideo", "-"], timeout=90)
    order = sorted(range(6), key=lambda au: inventory["packets"][au]["display_index"])
    size = audit.au2.FRAME_BYTES
    audit.require(len(data) == len(order) * size, "stock six-AU decode count changed")
    frames = {au: data[index * size:(index + 1) * size] for index, au in enumerate(order)}
    for item in reference["pictures"]:
        audit.require(sha256(frames[item["native_au"]]).hexdigest() == item["stock_i420_sha256"] and
                      all(sha256(frames[ref["reference_au"]]).hexdigest() == ref["reference_i420_sha256"]
                          for ref in item["native_references"]), "stock AU4/AU5 or reference plane bytes changed")
    return frames


def validate(records, frames, reference):
    out = []
    for picture in reference["pictures"]:
        au = picture["native_au"]
        limit = DIRECT[au]
        data = records[au]
        expected = next(sample for sample in picture["actual_first_modes"].values() if sample["address"] == 0)
        audit.require(list(data) == list(range(limit + 1)) and data[0]["NEXT_GRID"] == expected["original_motion_grid"] and
                      {phase: values for phase, *values in data[0]["CABAC"]} == expected["cabac"] and
                      data[limit]["NEXT_MB"][0][1] and len(data[limit]["COLOCATED"]) == 4,
                      f"bounded AU{au} trace differs from the sealed MB0 topology")
        pixels = audit.au2.macroblocks(frames[au], 0, limit)
        for mb, item in data.items():
            observed = tuple(bytes.fromhex(value) for _, value in sorted(item["RECON"]))
            audit.require(observed == pixels[mb] and len(item["PRED"]) == 3, f"stock AU{au} detailed pixels differ at MB{mb}")
        direct = data[limit]
        audit.require(all(row[1] == picture["native_references"][1]["ffmpeg_ref_poc"] for row in direct["COLOCATED"]),
                      f"native AU{au} Direct did not inherit its co-located AU3 P motion")
        out.append({"native_au": au, "coded_mb0_reconstruction_sha256": sha256(b"".join(pixels[0])).hexdigest(),
                    "first_direct": {"address": limit, "colocated_records": direct["COLOCATED"],
                                     "spatial_neighbors": direct["RASTER_DIRECT"], "result_motion_grid": direct["NEXT_GRID"]}})
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "reference_oracle", "fixture"):
        parser.add_argument(name, type=lambda val: Path(val).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    reference = json.loads(SOURCE.read_text())
    manifest = args.fixture / "packet_manifest.json"
    inventory = json.loads(manifest.read_text())
    prefix = args.reference_oracle / "private-original-au0-through-au5.h264"
    audit.require(audit.digest(args.reference_oracle / SOURCE.name) == audit.digest(SOURCE) and
                  audit.digest(manifest) == reference["packet_manifest_sha256"] and audit.digest(prefix) == reference["original_six_access_units_sha256"],
                  "expected the sealed six-AU source and reference oracle")
    args.work.mkdir(mode=0o700, parents=True)
    src = args.work / "src"
    shutil.copytree(args.reference_oracle / "src", src)
    hashes = instrument(src, reference["source_taps_sha256"])
    audit.au2.BASE.command(["make", "-j1"], src, args.work / "build.log")
    raw = args.work / RAW
    audit.au2.BASE.command([src / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, raw)
    records = details(raw)
    pictures = validate(records, stock(args.ffmpeg, prefix, inventory, reference), reference)
    detail = args.work / DETAIL
    detail.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    path = args.work / REPORT
    path.write_text(json.dumps({"prior_reference_source_sha256": audit.digest(SOURCE), "prefix_sha256": audit.digest(prefix),
                                "source_taps_sha256": hashes, "detailed_trace_sha256": audit.digest(detail), "pictures": pictures},
                               indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
