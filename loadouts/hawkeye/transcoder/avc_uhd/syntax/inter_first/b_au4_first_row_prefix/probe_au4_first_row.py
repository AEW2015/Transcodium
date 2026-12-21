#!/usr/bin/env python3
"""Capture original AU4 row-zero predictions and co-located AU3 motion."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
MB0 = HERE.parent / "b_two_reference_mb0"
sys.path.insert(0, str(MB0))
import probe_sony_two_reference_mb0 as probe

audit = probe.audit
LAST = 239
DETAIL = "private-au4-first-row-details.json"
REPORT = "sony-b-au4-first-row-source.json"


def instrument(source, pinned):
    hashes = {}
    old = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= 1)"
    new = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= {LAST})"
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        audit.require(audit.digest(path) == expected, f"sealed AU4/AU5 MB0 tap differs in {name}")
        text = path.read_text()
        audit.require(old in text, f"missing first AU4 address guard in {name}")
        path.write_text(text.replace(old, new))
        hashes[name] = audit.digest(path)
    return hashes


def summarize(records, frame, picture, previous):
    audit.require(list(records) == list(range(LAST + 1)), "stock original first-row coverage differs")
    stock = audit.au2.macroblocks(frame, 0, LAST)
    receipts = []
    for address, record in records.items():
        mb, = record["NEXT_MB"]
        pred = tuple(bytes.fromhex(value) for _, value in sorted(record["PRED"]))
        recon = tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"]))
        audit.require(tuple(map(len, pred)) == (256, 64, 64) and recon == stock[address] and
                      mb[-5:] == [1, 1, 1, 0, 1] and
                      all(cell[0] == 0 and cell[2:4] == [0, picture["native_references"][0]["ffmpeg_ref_poc"]]
                          for cell in record["NEXT_GRID"]), f"unexpected native row-zero coverage at MB{address}")
        if address < 2:
            audit.require(record == previous[str(address)], f"first-row oracle changed sealed AU4 MB{address}")
        audit.require(len(record["NEXT_GRID"]) == 16 and not mb[2], f"expected single-list inter MB{address}")
        geometry, = [name for flag, name in zip(mb[3:7], ("16x16", "16x8", "8x16", "8x8"), strict=True) if flag]
        state = {tag: values for tag, *values in record["CABAC"]}
        audit.require(state["terminate"][3] == 0 and bool(mb[0]) == bool(state["skip"][3]),
                      f"native first-row skip or terminate differs at MB{address}")
        if mb[1]:
            col = record["COLOCATED"]
            audit.require(len(col) == 4 and all(row[1] == picture["native_references"][1]["ffmpeg_ref_poc"] for row in col),
                          f"missing original AU3 co-located record for Direct MB{address}")
        receipts.append({"address": address, "geometry": geometry, "skip": bool(mb[0]), "direct": bool(mb[1]),
                         "stock_i420_mb_sha256": sha256(b"".join(recon)).hexdigest()})
    return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "mb0_oracle", "reference_oracle", "fixture"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    proof = json.loads((MB0 / probe.REPORT).read_text())
    reference = json.loads(probe.SOURCE.read_text())
    manifest_file = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    prefix = args.reference_oracle / "private-original-au0-through-au5.h264"
    prior_detail = args.mb0_oracle / probe.DETAIL
    audit.require(audit.digest(args.mb0_oracle / probe.REPORT) == audit.digest(MB0 / probe.REPORT) and
                  audit.digest(prior_detail) == proof["detailed_trace_sha256"] and
                  audit.digest(args.reference_oracle / probe.SOURCE.name) == audit.digest(probe.SOURCE) and
                  audit.digest(prefix) == proof["prefix_sha256"] == reference["original_six_access_units_sha256"] and
                  audit.digest(manifest_file) == reference["packet_manifest_sha256"],
                  "expected sealed original AU4/AU5 sources and pinned native prefix")
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.mb0_oracle / "src", source)
    hashes = instrument(source, proof["source_taps_sha256"])
    audit.au2.BASE.command(["make", "-j1"], source, args.work / "build.log")
    trace = args.work / "private-native-au4-first-row.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, trace)
    records = probe.details(trace)[4]
    stock = probe.stock(args.ffmpeg, prefix, manifest, reference)
    case = summarize(records, stock[4], reference["pictures"][0], json.loads(prior_detail.read_text())["4"])
    private = args.work / DETAIL
    private.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    destination = args.work / REPORT
    destination.write_text(json.dumps({"schema": "hawkeye-sony-au4-first-row-source-v1", "source_au": 4,
                                      "prefix_sha256": audit.digest(prefix), "native_mb0_source_sha256": audit.digest(MB0 / probe.REPORT),
                                      "native_reference_source_sha256": audit.digest(probe.SOURCE),
                                      "original_source_trace_details_sha256": audit.digest(private), "source_taps_sha256": hashes,
                                      "source_probe_sha256": audit.digest(Path(__file__)), "macroblocks": case}, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
