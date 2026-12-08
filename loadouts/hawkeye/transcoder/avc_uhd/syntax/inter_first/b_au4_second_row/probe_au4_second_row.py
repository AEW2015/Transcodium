#!/usr/bin/env python3
"""Preserve the original AU4 first row and tap its second row's genuine motion inputs."""

import argparse
import json
from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
FIRST = HERE.parent / "b_au4_first_row_prefix"
sys.path.insert(0, str(FIRST))
import probe_au4_first_row as first

audit, probe = first.audit, first.probe
FIRST_LAST = first.LAST
LAST = 479
DETAIL = "private-au4-first-two-rows.json"
REPORT = "sony-b-au4-second-row-source.json"
FIRST_SOURCE = FIRST / first.REPORT


def instrument(source, pinned):
    hashes = {}
    old = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= {FIRST_LAST})"
    new = f"(sl->poc_lsb == 1 && {audit.au2.ADDRESS} <= {LAST})"
    for name, expected in pinned.items():
        path = source / "libavcodec" / name
        audit.require(audit.digest(path) == expected, f"sealed AU4 first-row tap differs in {name}")
        content = path.read_text()
        audit.require(old in content, f"expected the first-row bound in {name}")
        path.write_text(content.replace(old, new))
        hashes[name] = audit.digest(path)
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "first_oracle", "reference_oracle", "fixture"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    expected = json.loads(FIRST_SOURCE.read_text())
    reference = json.loads(probe.SOURCE.read_text())
    manifest_file = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_file.read_text())
    prefix = args.reference_oracle / "private-original-au0-through-au5.h264"
    prior_detail = args.first_oracle / first.DETAIL
    audit.require(audit.digest(args.first_oracle / first.REPORT) == audit.digest(FIRST_SOURCE) and
                  audit.digest(prior_detail) == expected["original_source_trace_details_sha256"] and
                  audit.digest(args.reference_oracle / probe.SOURCE.name) == audit.digest(probe.SOURCE) and
                  audit.digest(prefix) == expected["prefix_sha256"] == reference["original_six_access_units_sha256"] and
                  audit.digest(manifest_file) == reference["packet_manifest_sha256"],
                  "expected the sealed original first-row probe and six-AU source")
    prior = json.loads(prior_detail.read_text())
    args.work.mkdir(mode=0o700, parents=True)
    source = args.work / "src"
    shutil.copytree(args.first_oracle / "src", source)
    hashes = instrument(source, expected["source_taps_sha256"])
    audit.au2.BASE.command(["make", "-j1"], source, args.work / "build.log")
    trace = args.work / "private-native-au4-second-row.log"
    audit.au2.BASE.command([source / "ffmpeg", "-hide_banner", "-nostdin", "-v", "repeat+info", "-xerror", "-threads", "1",
                            "-f", "h264", "-i", prefix, "-map", "0:v:0", "-f", "null", "-"], args.work, trace)
    records = probe.details(trace)[4]
    stock = probe.stock(args.ffmpeg, prefix, manifest, reference)
    audit.require(all(records[int(index)] == item for index, item in prior.items()), "second-row probe changed a sealed first-row record")
    first.LAST = LAST
    try:
        observed = first.summarize(records, stock[4], reference["pictures"][0], prior)
    finally:
        first.LAST = FIRST_LAST
    audit.require(observed[:FIRST_LAST + 1] == expected["macroblocks"], "first-row stock pixel or mode inventory changed")
    detail = args.work / DETAIL
    detail.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    destination = args.work / REPORT
    destination.write_text(json.dumps({"schema": "hawkeye-sony-au4-native-second-row-source-v1", "source_au": 4,
                                      "prefix_sha256": audit.digest(prefix), "first_row_source_sha256": audit.digest(FIRST_SOURCE),
                                      "original_source_trace_details_sha256": audit.digest(detail),
                                      "source_taps_sha256": hashes, "source_probe_sha256": audit.digest(Path(__file__)),
                                      "macroblocks": observed[FIRST_LAST + 1:]}, indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
