#!/usr/bin/env python3
"""Capture stock motion and reconstruction for AU4's second original VCL."""

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
FIRST = HERE.parent / "b_au4_first_vcl"
sys.path.insert(0, str(FIRST))
import probe_au4_vcl as first

audit, probe = first.audit, first.probe
START, LAST = first.LAST + 1, 7919
COLUMNS = 240
DETAIL = "private-au4-second-vcl-details.json"
STOCK = "private-au4-second-vcl-stock.i420"
REPORT = "sony-b-au4-vcl2-source.json"
PRIOR = FIRST / first.REPORT


def require_memory_headroom():
    memory = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:"))
    audit.require(memory >= 18 * 1024 * 1024, f"available memory {memory / 1024**2:.2f} GiB is below 18 GiB")


def instrument(source, pinned):
    hashes = {}
    coord = audit.au2.ADDRESS
    old = f"(sl->poc_lsb == 1 && {coord} <= {first.LAST})"
    new = f"(sl->poc_lsb == 1 && {coord} >= {START} && {coord} <= {LAST})"
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        audit.require(audit.digest(path) == expected, f"sealed first VCL source tap differs in {name}")
        text = path.read_text()
        audit.require(old in text, f"missing first VCL guard in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = audit.digest(path)
    return hashes


def inventory(records, frame, picture):
    audit.require(list(records) == list(range(START, LAST + 1)), "original second VCL macroblock count differs")
    stock = audit.au2.macroblocks(frame, START, LAST)
    au0, au3 = (reference["ffmpeg_ref_poc"] for reference in picture["native_references"])
    modes = Counter()
    for address, item in records.items():
        mb, = item["NEXT_MB"]
        reconstructed = tuple(bytes.fromhex(value) for _, value in sorted(item["RECON"]))
        audit.require(reconstructed == stock[address - START] and tuple(len(value) for _, value in sorted(item["PRED"])) ==
                      (512, 128, 128) and mb[-5:] == [1, 1, 1, 0, 1] and not mb[2] and not mb[6],
                      f"unsupported or non-stock original AU4 macroblock at MB{address}")
        audit.require(len(item["NEXT_GRID"]) == 16 and all(cell[0] == 0 and cell[2:4] == [0, au0] for cell in item["NEXT_GRID"]),
                      f"unexpected original reference ownership at MB{address}")
        if mb[1]:
            audit.require(len(item["COLOCATED"]) == 4 and all(entry[1] == au3 for entry in item["COLOCATED"]) and
                          len({tuple(cell[4:]) for cell in item["NEXT_GRID"]}) == 1, f"unsupported original Direct at MB{address}")
        steps = {name: values for name, *values in item["CABAC"]}
        audit.require(steps["terminate"][3] == (address == LAST), f"positive terminate disagrees at original MB{address}")
        modes["skip" if mb[0] else "direct" if mb[1] else "16x8" if mb[4] else "8x16" if mb[5] else "16x16"] += 1
    terminal = [LAST, *next(values for tag, *values in records[LAST]["CABAC"] if tag == "terminate")]
    audit.require(terminal == picture["slices"][1]["native_positive_terminate"], "original second VCL CABAC stop differs")
    return modes, terminal


def stock_strip(frame):
    result = bytearray()
    plane = 0
    for width, height, block_height in ((3840, 2160, 16), (1920, 1080, 8), (1920, 1080, 8)):
        begin, end = START // COLUMNS * block_height, (LAST + 1) // COLUMNS * block_height
        result.extend(frame[plane + begin * width:plane + end * width])
        plane += width * height
    audit.require(plane == len(frame) and len(result) == (LAST - START + 1) * 384, "unexpected VCL1 planar sample count")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "first_oracle", "reference_oracle", "fixture"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    prior, original = (json.loads(path.read_text()) for path in (PRIOR, probe.SOURCE))
    manifest_file = args.fixture / "packet_manifest.json"
    prefix = args.reference_oracle / "private-original-au0-through-au5.h264"
    audit.require(audit.digest(args.first_oracle / PRIOR.name) == audit.digest(PRIOR) and
                  audit.digest(args.reference_oracle / probe.SOURCE.name) == audit.digest(probe.SOURCE) and
                  audit.digest(prefix) == prior["prefix_sha256"] == original["original_six_access_units_sha256"] and
                  audit.digest(manifest_file) == original["packet_manifest_sha256"], "expected pinned VCL0 and original AU4 source")
    require_memory_headroom()
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.first_oracle / "src", source)
    hashes = instrument(source, prior["source_taps_sha256"])
    audit.au2.BASE.command(["make", "-j1"], source, args.work / "build.log")
    trace = args.work / "private-original-au4-vcl2.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, trace)
    records = probe.details(trace)[4]
    picture = original["pictures"][0]
    stock = probe.stock(args.ffmpeg, prefix, json.loads(manifest_file.read_text()), original)[4]
    modes, terminal = inventory(records, stock, picture)
    detail, strip = args.work / DETAIL, args.work / STOCK
    detail.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    stock_content = stock_strip(stock)
    strip.write_bytes(stock_content)
    result = {"schema": "hawkeye-sony-au4-second-vcl-source-v1", "source_au": 4, "vcl_index": 1, "native_span": [START, LAST],
              "prior_first_vcl_source_sha256": audit.digest(PRIOR), "prefix_sha256": audit.digest(prefix),
              "source_taps_sha256": hashes, "source_probe_sha256": audit.digest(Path(__file__)),
              "original_source_trace_details_sha256": audit.digest(detail), "stock_i420_sha256": audit.digest(strip),
              "stock_planar_width": 3840, "stock_planar_height": (LAST - START + 1) // COLUMNS * 16,
              "stock_i420_bytes": len(stock_content), "native_positive_terminate": terminal,
              "native_cabac_payload_bytes": picture["slices"][1]["cabac_payload_bytes"], "native_mode_counts": dict(sorted(modes.items()))}
    output = args.work / REPORT
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
