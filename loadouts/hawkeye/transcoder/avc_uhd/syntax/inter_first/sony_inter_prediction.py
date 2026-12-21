#!/usr/bin/env python3
"""Check original P/B MVD bins and stock pre-residual predictor samples from the pinned I frame."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import sys


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "native_row"))
import test_sony_native_row as row
from probe_sony_inter import SOURCE_ARCHIVE_SHA256, probe
from verify_sony_first_i_picture import FIELD, SECTION


NATIVE_I = AVC / "syntax/native_picture/sony-native-i-picture.json"
PICTURE = AVC / "reference/sony-first-i-picture.json"
TAPS = (1, -5, 20, 20, -5, 1)
DIMENSIONS = ((3840, 2160), (1920, 1080), (1920, 1080))
CASES = ((1, -2, "B", 6, 2), (3, 3, "P", 5, 0))


def h264_headers(path):
    sets, packets = {}, []
    sections = SECTION.split(path.read_text())
    for kind, body in zip(sections[1::2], sections[2::2], strict=True):
        scalars = {name: int(value) for name, value in FIELD.findall(body)}
        if kind.startswith("Packet:"):
            packets.append({})
        elif kind == "Picture Parameter Set":
            sets[scalars["pic_parameter_set_id"]] = scalars
        elif kind == "Slice Header" and packets and not packets[-1]:
            packets[-1].update(scalars)
    return sets, packets


def sample(plane, width, height, x, y):
    return plane[min(height - 1, max(0, y)) * width + min(width - 1, max(0, x))]


def luma(plane, width, height, x_qpel, y_qpel):
    x, dx = divmod(x_qpel, 4)
    y, dy = divmod(y_qpel, 4)

    def at(col, line):
        return sample(plane, width, height, col, line)

    def clip(value):
        return min(255, max(0, value))

    def half(x_half, y_half):
        col, fx = divmod(x_half, 2)
        line, fy = divmod(y_half, 2)
        if fx and fy:
            total = sum(tx * ty * at(col + dx - 2, line + dy - 2)
                        for dx, tx in enumerate(TAPS) for dy, ty in enumerate(TAPS))
            return clip((total + 512) // 1024)
        if fx:
            return clip((sum(tap * at(col + delta - 2, line) for delta, tap in enumerate(TAPS)) + 16) // 32)
        if fy:
            return clip((sum(tap * at(col, line + delta - 2) for delta, tap in enumerate(TAPS)) + 16) // 32)
        return at(col, line)

    if not (dx & 1 or dy & 1):
        return half(2*x + dx//2, 2*y + dy//2)
    if (dx & 1) and (dy & 1):
        p = half(2*x + 1, 2*(y + (dy == 3)))
        q = half(2*(x + (dx == 3)), 2*y + 1)
    elif dx & 1:
        p = half(2*x + dx//2, 2*y + dy//2)
        q = half(2*x + dx//2 + 1, 2*y + dy//2)
    else:
        p = half(2*x + dx//2, 2*y + dy//2)
        q = half(2*x + dx//2, 2*y + dy//2 + 1)
    return (p + q + 1) // 2


def chroma(plane, width, height, x_eighth, y_eighth):
    x, fx = divmod(x_eighth, 8)
    y, fy = divmod(y_eighth, 8)
    weighted = sum((fx if dx else 8 - fx) * (fy if dy else 8 - fy) * sample(plane, width, height, x + dx, y + dy)
                   for dx in (0, 1) for dy in (0, 1))
    return (weighted + 32) // 64


def mvd(cabac, base):
    if cabac.decision(base) == 0:
        return 0
    level = 1
    while level < 9 and cabac.decision(base + 3 + min(level - 1, 3)):
        level += 1
    if level == 9:
        order = 3
        while cabac.bypass():
            level += 1 << order
            order += 1
            row.require(order <= 24, "MVD bypass prefix overflow")
        level += sum(cabac.bypass() << bit for bit in reversed(range(order)))
    return -level if cabac.bypass() else level


def checkpoints(fixture, manifest, path, headers, actual):
    pps, syntax = h264_headers(headers)
    sample_rows = {}
    for line in path.read_text().splitlines():
        fields = line.split()
        if (int(fields[0]), int(fields[1])) in {(1, 0), (3, 0)}:
            sample_rows[int(fields[0])] = fields
    row.require(set(sample_rows) == {1, 3}, "prior tested source P/B syntax checkpoints are required")
    rom = [int(value, 16) for value in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())][512:1024]
    arithmetic = runpy.run_path(str(row.REFERENCE))
    cases = []
    for au, poc, kind, slice_type, mb_type in CASES:
        fields = sample_rows[au]
        row.require(list(map(int, fields[2:3] + fields[4:5] + fields[6:11])) ==
                    [slice_type, 0, mb_type, 1, 16, 16, 1 if kind == "P" else 2],
                    "expected the prior verified native uni-predicted 16x16 header")
        event = actual[poc]
        row.require(event["reference_poc"] == 0 and event["ref_index"] == 0 and event["kind"] == (2 if kind == "P" else 3) and
                    event["ref_list"] == (kind == "B"), "first native inter source does not reference pinned I picture")
        slice_header = syntax[au]
        parameter_set = pps[slice_header["pic_parameter_set_id"]]
        ref_list = event["ref_list"]
        reference_count = (slice_header[f"num_ref_idx_l{ref_list}_active_minus1"]
                           if slice_header["num_ref_idx_active_override_flag"]
                           else parameter_set[f"num_ref_idx_l{ref_list}_default_active_minus1"]) + 1
        row.require(reference_count == 1 and not parameter_set["weighted_pred_flag"] and
                    parameter_set["weighted_bipred_idc"] == 0, "expected one unweighted active reference")
        payload = row.original_nal(fixture, manifest, {"au": au, "first_mb": 0})
        prefix = bytes.fromhex(fields[-1])
        start = payload[:64].find(prefix)
        row.require(start >= 0 and payload[:64].find(prefix, start + 1) < 0,
                    "verified P/B CABAC prefix did not identify native slice bytes")
        cabac = row.Cabac(payload[start:], int(fields[3]), rom, arithmetic)
        row.require(cabac.initial == int(fields[5]), "native P/B CABAC offset differs")
        contexts = (11, 14, 15, 16) if kind == "P" else (24, 27, 30, 32)
        expected = (0, 0, 0, 0) if kind == "P" else (0, 1, 0, 1)
        row.require(tuple(cabac.decision(context) for context in contexts) == expected and
                    cabac.position() == tuple(map(int, (fields[12], fields[14], fields[15]))),
                    "live arithmetic differs at previously verified P/B type boundary")
        start_state = cabac.position()
        # Slice-start A/B/C are unavailable, so the derived predictor is zero
        # and the single active reference does not have a ref_idx syntax bin.
        vector = mvd(cabac, 40), mvd(cabac, 47)
        row.require(vector == (event["mv_x_qpel"], event["mv_y_qpel"]), "source MVD differs from final stock motion")
        cases.append({"native_access_unit": au, "native_pts": manifest["packets"][au]["pts"], "poc": poc,
                      "normalized_mb_type": mb_type, "slice_type": kind, "first_macroblock": 0,
                      "previously_verified_post_type_bits_range_offset": list(start_state),
                      "actual_post_mvd_bits_range_offset": list(cabac.position()), **event})
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "type_vectors", "native_picture_work", "archive"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    pinned = json.loads(PICTURE.read_text())
    native_i = json.loads(NATIVE_I.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    row.require(row.digest(manifest_path) == pinned["packet_manifest_sha256"] and
                row.digest(args.headers) == pinned["trace_headers_sha256"], "expected the original pinned fixture")
    reference = args.native_picture_work / "rtl-gaps-0.i420"
    image = reference.read_bytes()
    ref_sha = sha256(image).hexdigest()
    row.require(ref_sha == native_i["stock_i420_sha256"] == pinned["stock_and_instrumented_i420_sha256"],
                "the inter reference must be the pinned reconstructed native RTL I420 picture")
    actual, stock, instrumentation_sha, prefix_sha = probe(args.archive, args.fixture, manifest, work, args.jobs)
    cases = checkpoints(args.fixture, manifest, args.type_vectors, args.headers, actual)
    planes, start = [], 0
    for width, height in DIMENSIONS:
        planes.append(image[start:start + width*height])
        start += width*height
    for case in cases:
        mv_x, mv_y = case["mv_x_qpel"], case["mv_y_qpel"]
        predictions = []
        for index, ((width, height), plane) in enumerate(zip(DIMENSIONS, planes, strict=True)):
            size, units = (8, 8) if index else (16, 4)
            predict = chroma if index else luma
            data = bytes(predict(plane, width, height, units*x + mv_x, units*y + mv_y)
                         for y in range(size) for x in range(size))
            row.require(data == stock[case["poc"], index],
                        f"independent prediction differs for POC {case['poc']}, plane {index}")
            predictions.append({"plane": index, "matched_samples": len(data), "sample_sha256": sha256(data).hexdigest()})
        case["predicted_planes"] = predictions
    receipt = {"scope": "Original first Sony P and B macroblocks through independent CABAC MVD and stock predictor samples",
               "motion_prediction_is_rtl": False, "physical_hardware": False,
               "original_source_sha256": pinned["source_sha256"], "native_reference_rtl_au": 0, "reference_poc": 0,
               "reference_rtl_i420_sha256": ref_sha, "native_source_prefix_sha256": prefix_sha,
               "ffmpeg_source_archive_sha256": SOURCE_ARCHIVE_SHA256, "instrumented_ffmpeg_source_sha256": instrumentation_sha,
               "original_mb_type_vectors_sha256": row.digest(args.type_vectors),
               "cases": cases, "total_stock_predictor_samples": sum(field["matched_samples"] for case in cases
                                                                    for field in case["predicted_planes"])}
    destination = work / "sony-first-inter.json"
    destination.write_text(json.dumps(receipt, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
