#!/usr/bin/env python3
"""Tap the complete original AU4 VCL0 while preserving the sealed two-row oracle."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
SECOND = HERE.parent / "b_au4_second_row"
sys.path.insert(0, str(SECOND))
import probe_au4_second_row as two

audit, probe = two.audit, two.probe
LAST = 3839
DETAIL = "private-au4-vcl1-details.json"
STOCK = "private-au4-vcl1-stock.i420"
REPORT = "sony-b-au4-vcl1-source.json"
TWO_SOURCE = SECOND / two.REPORT


def instrument(source, pinned):
    hashes = {}
    old = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= {two.LAST})"
    new = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= {LAST})"
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        audit.require(audit.digest(path) == expected, f"sealed second-row source tap differs in {name}")
        text = path.read_text()
        audit.require(old in text, f"missing two-row guard in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = audit.digest(path)
    return hashes


def inventory(records, frame, source):
    audit.require(list(records) == list(range(LAST + 1)), "original first VCL macroblock count differs")
    stock = audit.au2.macroblocks(frame, 0, LAST)
    modes = Counter()
    for address, case in records.items():
        mb, = case["NEXT_MB"]
        reconstructed = tuple(bytes.fromhex(value) for _, value in sorted(case["RECON"]))
        prediction = tuple(bytes.fromhex(value) for _, value in sorted(case["PRED"]))
        audit.require(reconstructed == stock[address] and tuple(map(len, prediction)) == (256, 64, 64) and
                      mb[-5:] == [1, 1, 1, 0, 1] and not mb[2] and not mb[6],
                      f"unsupported or non-stock original AU4 macroblock at MB{address}")
        audit.require(len(case["NEXT_GRID"]) == 16 and all(
            cell[0] == 0 and cell[2:4] == [0, source["native_references"][0]["ffmpeg_ref_poc"]] for cell in case["NEXT_GRID"]),
            f"unexpected original reference ownership at MB{address}")
        if mb[1]:
            audit.require(len(case["COLOCATED"]) == 4 and all(
                col[1] == source["native_references"][1]["ffmpeg_ref_poc"] for col in case["COLOCATED"]) and
                len({tuple(cell[4:]) for cell in case["NEXT_GRID"]}) == 1,
                f"unsupported co-located original motion at MB{address}")
        steps = {name: values for name, *values in case["CABAC"]}
        audit.require(steps["terminate"][3] == (address == LAST), f"positive terminate disagrees at original MB{address}")
        mode = "skip" if mb[0] else "direct" if mb[1] else "16x8" if mb[4] else "8x16" if mb[5] else "16x16"
        modes[mode] += 1
    termina = [LAST, *next(values for tag, *values in records[LAST]["CABAC"] if tag == "terminate")]
    audit.require(termina == source["slices"][0]["native_positive_terminate"],
                  "positive original first VCL CABAC checkpoint differs")
    return modes, termina


def stock_strip(frame):
    result = bytearray()
    start = 0
    for width, height in ((3840, 2160), (1920, 1080), (1920, 1080)):
        rows = (height * (LAST + 1)) // 32400
        result.extend(frame[start:start + rows * width])
        start += width * height
    audit.require(start == len(frame) and len(result) == (LAST + 1) * 384, "wrong first VCL planar sample extent")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "second_oracle", "reference_oracle", "fixture"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    prior = json.loads(TWO_SOURCE.read_text())
    reference = json.loads(probe.SOURCE.read_text())
    manifest_file = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    prefix = args.reference_oracle / "private-original-au0-through-au5.h264"
    previous = args.second_oracle / two.DETAIL
    audit.require(audit.digest(args.second_oracle / two.REPORT) == audit.digest(TWO_SOURCE) and
                  audit.digest(previous) == prior["original_source_trace_details_sha256"] and
                  audit.digest(args.reference_oracle / probe.SOURCE.name) == audit.digest(probe.SOURCE) and
                  audit.digest(prefix) == prior["prefix_sha256"] == reference["original_six_access_units_sha256"] and
                  audit.digest(manifest_file) == reference["packet_manifest_sha256"],
                  "expected the sealed two-row probe and six-AU source")
    previous_rows = json.loads(previous.read_text())
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.second_oracle / "src", source)
    hashes = instrument(source, prior["source_taps_sha256"])
    audit.au2.BASE.command(["make", "-j1"], source, args.work / "build.log")
    trace = args.work / "private-original-au4-vcl1.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, trace)
    records = probe.details(trace)[4]
    audit.require(all(records[int(index)] == case for index, case in previous_rows.items()),
                  "expanded original VCL probe changed a sealed two-row record")
    stock = probe.stock(args.ffmpeg, prefix, manifest, reference)[4]
    modes, terminator = inventory(records, stock, reference["pictures"][0])
    detail, strip = args.work / DETAIL, args.work / STOCK
    detail.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    strip.write_bytes(stock_strip(stock))
    result = {"schema": "hawkeye-sony-au4-first-vcl-source-v1", "source_au": 4, "native_span": [0, LAST],
              "prior_two_row_source_sha256": audit.digest(TWO_SOURCE), "prefix_sha256": audit.digest(prefix),
              "original_source_trace_details_sha256": audit.digest(detail), "source_taps_sha256": hashes,
              "source_probe_sha256": audit.digest(Path(__file__)), "stock_planar_width": 3840, "stock_planar_height": 256,
              "stock_vcl_i420_bytes": strip.stat().st_size, "stock_vcl_i420_sha256": audit.digest(strip),
              "native_positive_terminate": terminator, "native_cabac_payload_bytes": reference["pictures"][0]["slices"][0]["cabac_payload_bytes"],
              "native_mode_counts": dict(sorted(modes.items()))}
    output = args.work / REPORT
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
