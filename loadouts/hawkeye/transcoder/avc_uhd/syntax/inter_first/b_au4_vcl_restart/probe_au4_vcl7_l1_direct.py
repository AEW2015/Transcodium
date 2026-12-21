#!/usr/bin/env python3
"""Seal the original AU4 VCL7 intra, native L1 Spatial Direct and next inter row."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from probe_au4_vcl3 import EXTENSION, audit, probe
from replay_au4_packed_reference import HERE, digest, require
from replay_au4_vcl3_sparse import HEADERS_SHA, first
from replay_au4_vcl5_first_intra import THIRD, intra_vectors, tap_source


START, INTRA, DIRECT, LAST = 24240, 27575, 27813, 27815
RESULT = "sony-b-au4-vcl7-l1-direct-source.json"
RECORDS = "private-vcl7-records.json"
STOCK = "private-vcl7-stock-macroblocks.i420"
INTRA_FILE = f"private-intra-{INTRA}.txt"


def slice_syntax(item):
    mb, = item["NEXT_MB"]
    return [mb, item.get("NEXT_GRID", []), item.get("SLICE_SUB", []), dict((name, values) for name, *values in item["CABAC"])]


def archived_slice(path, header):
    first, last = header["first_mb"], header["last_mb"]
    records = defaultdict(lambda: defaultdict(list))
    with path.open() as stream:
        for line in stream:
            if "HAWKEYE_" not in line:
                continue
            if ref := probe.audit.REFERENCE_TAG.search(line):
                tag, poc, values = ref.groups()
                if poc == "1" and tag != "PICTURE_END":
                    address, *record = map(int, values.split())
                    if first <= address <= last:
                        records[address][tag].append(record)
            elif cabac := probe.audit.CABAC_TAG.search(line):
                poc, address, phase, fields = cabac.groups()
                address = int(address)
                if poc == "1" and first <= address <= last:
                    records[address]["CABAC"].append((phase, *map(int, fields.split())))
    canonical = {address: slice_syntax(records[address]) for address in range(first, last + 1)}
    syntax = sha256()
    for address, entry in canonical.items():
        syntax.update(json.dumps([address, *entry], separators=(",", ":")).encode() + b"\n")
    require(syntax.hexdigest() == header["cabac_and_reference_trace_sha256"], "archived original VCL7 source trace differs from its sealed digest")
    return canonical


def plane_hash(planes):
    return {name: sha256(data).hexdigest() for name, data in zip(("Y", "Cb", "Cr"), planes, strict=True)}


def intra_fixture(args, source, records, stock, address=INTRA):
    modes = [{"stage": mode, "values": list(map(int, values.split()))} for mode, values in
             re.findall(rf"HAWKEYE_B_INTRA {address} (\w+) ([^\n]+)", source.read_text())]
    native = records[address]["NEXT_MB"][0]
    require(native[2] and native[8] and len(modes) == 6, "expected the first original VCL7 I_8x8 mode trace")
    levels = args.output / f"private-intra-levels-{address}.log"
    levels.write_text("".join(f"HAWKEYE_NEXT_LEVEL {THIRD.RECT.split.POC} {address} " + " ".join(map(str, values)) + "\n"
                              for values in records[address]["LEVEL"]))
    rows = {neighbor: {"cabac": slice_syntax(records[neighbor])[3]} for neighbor in (address - 1, address)}
    rows[address].update(cbp=native[7], qp=native[9], qp_delta=native[10])
    (path, metadata), = intra_vectors(args.output, rows, stock, levels, args.headers,
                                     [{"address": address, "transform_8x8": native[8], "modes": modes}])
    scaling = first.BASE.expected_from_trace(args.headers)[2][2]
    weights = []
    for category, size in ((6, 64), (1, 16), (2, 16)):
        entries = sorted((position, weight) for matrix, _, position, weight in scaling if matrix == category)
        require([position for position, _ in entries] == list(range(size)), "missing AU4 intra scaling list")
        weights.append(bytes(weight for _, weight in entries).hex())
    lines = path.read_text().splitlines()
    edges, _, pixels, _, _ = lines[-1].split()
    lines[-1] = " ".join((edges, weights[0], pixels, weights[1], weights[2]))
    path.write_text("\n".join(lines) + "\n")
    metadata["au4_intra_scaling_list_sha256"] = [sha256(bytes.fromhex(values)).hexdigest() for values in weights]
    metadata["stock_plane_sha256"] = plane_hash(stock[address])
    metadata["cabac"] = slice_syntax(records[address])[3]
    return path, metadata


def run(args):
    native = json.loads(probe.SOURCE.read_text())
    extension = json.loads(EXTENSION.read_text())
    header = native["pictures"][0]["slices"][6]
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg and digest(Path(ffmpeg)) == extension["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest) == native["packet_manifest_sha256"] and
            digest(args.headers) == HEADERS_SHA, "expected pinned original Sony source pack and stock FFmpeg")
    args.output.mkdir(mode=0o700)
    old = archived_slice(args.reference / "private-original-au4-au5-trace.log", header)
    with TemporaryDirectory(dir=args.output, prefix="producer-") as source_workspace:
        trace, taps = tap_source(args, prefix, LAST, Path(source_workspace), start=START, intra_mb=INTRA)
        records = probe.details(trace)[4]
    require(list(records) == list(range(START, LAST + 1)) and
            all(slice_syntax(record) == old[address] for address, record in records.items()),
            "instrumented original prefix diverged from sealed VCL7 CABAC, geometry or reference syntax")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest.read_text()), native)[4]
    stock = dict(zip(range(START, LAST + 1), audit.au2.macroblocks(frame, START, LAST), strict=True))
    for address, record in records.items():
        require(tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"])) == stock[address],
                f"instrumented reconstruction differs from independent stock at MB{address}")
    intra, intra_meta = intra_fixture(args, trace, records, stock)
    l1 = [address for address, record in records.items() if record.get("NEXT_GRID") and record["NEXT_GRID"][0][0] == 1]
    require(l1 == [27572, 27573, 27574, 27812, 27813, 27814, 27815] and
            [address for address, record in records.items() if record["NEXT_MB"][0][2]] == [INTRA],
            "original direct witness reference/intra inventory changed")
    actual = records[DIRECT]
    direct_grid = actual["NEXT_GRID"]
    require(actual["NEXT_MB"][0][1] and all(record == [1, index, 0, 65539, 16, 0] for index, record in enumerate(direct_grid)),
            "original L1 Spatial Direct motion changed")
    direct_meta = {"macroblock": DIRECT, "motion_qpel": [16, 0], "list": 1, "reference_entry": 0, "reference_ffmpeg_poc": 65539,
                   "source_neighbor_records": actual["RASTER_DIRECT"], "colocated_AU3_records": actual["COLOCATED"],
                   "cabac": slice_syntax(actual)[3], "stock_plane_sha256": plane_hash(stock[DIRECT]),
                   "prediction_plane_sha256": plane_hash([bytes.fromhex(value) for _, value in sorted(actual["PRED"])])}
    stock_path = args.output / STOCK
    with stock_path.open("xb") as stream:
        for planes in stock.values():
            stream.write(b"".join(planes))
    records_path = args.output / RECORDS
    records_path.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    result = {"schema": "hawkeye-sony-original-vcl7-l1-direct-source-v1", "source_au": 4, "source_vcl": 7,
              "native_span": [START, LAST], "original_cabac_payload_sha256": header["cabac_payload_sha256"],
              "whole_slice_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"],
              "ffmpeg_source_taps_sha256": taps, "private_records_sha256": digest(records_path),
              "stock_macroblock_order_i420_sha256": digest(stock_path), "stock_macroblock_order_i420_bytes": stock_path.stat().st_size,
              "stock_full_au4_sha256": native["pictures"][0]["stock_i420_sha256"], "stock_ffmpeg_sha256": digest(Path(ffmpeg)),
              "first_intra_vector_sha256": digest(intra), "first_intra": intra_meta,
              "native_L1_macroblocks": l1, "first_L1_spatial_direct": direct_meta}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(f"sealed original VCL7 through MB{LAST}, first intra MB{INTRA}, L1 Direct MB{DIRECT}", flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "output", "reference", "fixture", "headers"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    run(parser.parse_args())
