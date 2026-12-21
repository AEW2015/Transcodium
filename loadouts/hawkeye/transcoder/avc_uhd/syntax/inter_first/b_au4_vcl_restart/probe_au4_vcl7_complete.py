#!/usr/bin/env python3
"""Seal complete original Sony AU4 VCL7 and both stock intra fixtures."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from probe_au4_vcl3 import EXTENSION, audit, probe
from probe_au4_vcl7_l1_direct import INTRA, LAST as PRIOR_LAST, RECORDS, RESULT as PRIOR, START, STOCK, archived_slice, intra_fixture, slice_syntax
from replay_au4_packed_reference import HERE, digest, require
from replay_au4_vcl3_sparse import HEADERS_SHA
from replay_au4_vcl5_first_intra import tap_source


LAST = 28319
SECOND_INTRA = 28059
RESULT = "sony-b-au4-vcl7-complete-source.json"


def run(args):
    native = json.loads(probe.SOURCE.read_text())
    extension = json.loads(EXTENSION.read_text())
    prior = json.loads((HERE / PRIOR).read_text())
    header = native["pictures"][0]["slices"][6]
    prefix = args.reference / "private-original-au0-through-au5.h264"
    manifest = args.fixture / "packet_manifest.json"
    ffmpeg = shutil.which(args.ffmpeg)
    require(ffmpeg and digest(Path(ffmpeg)) == extension["stock_ffmpeg_sha256"] and
            digest(prefix) == native["original_six_access_units_sha256"] and digest(manifest) == native["packet_manifest_sha256"] and
            digest(args.headers) == HEADERS_SHA, "expected pinned original Sony source pack and stock FFmpeg")
    args.output.mkdir(mode=0o700)
    archived = archived_slice(args.reference / "private-original-au4-au5-trace.log", header)
    with TemporaryDirectory(dir=args.output, prefix="producer-") as source_workspace:
        trace, taps = tap_source(args, prefix, LAST, Path(source_workspace), start=START, intra_mb=(INTRA, SECOND_INTRA))
        records = probe.details(trace)[4]
    require(list(records) == list(range(START, LAST + 1)) and
            all(slice_syntax(record) == archived[address] for address, record in records.items()),
            "instrumented complete VCL7 differs from its sealed original texture and syntax")
    partial = {address: records[address] for address in range(START, PRIOR_LAST + 1)}
    require(sha256((json.dumps(partial, separators=(",", ":")) + "\n").encode()).hexdigest() == prior["private_records_sha256"],
            "complete source changed the prior L1 Direct prefix")
    frame = probe.stock(ffmpeg, prefix, json.loads(manifest.read_text()), native)[4]
    all_stock = audit.au2.macroblocks(frame, 0, LAST)
    stock = {address: all_stock[address] for address in range(START, LAST + 1)}
    for address, record in records.items():
        require(tuple(bytes.fromhex(value) for _, value in sorted(record["RECON"])) == stock[address],
                f"instrumented reconstruction differs from independent stock at MB{address}")
    intras = [address for address, record in records.items() if record["NEXT_MB"][0][2]]
    l1 = [address for address, record in records.items() if record.get("NEXT_GRID") and record["NEXT_GRID"][0][0] == 1]
    require(intras == [INTRA, SECOND_INTRA] and l1 == prior["native_L1_macroblocks"] and
            [LAST, *archived[LAST][3]["terminate"]] == header["native_positive_terminate"],
            "complete original VCL7 intra/L1 inventory or positive termination changed")
    intra = {}
    for address in intras:
        path, metadata = intra_fixture(args, trace, records, stock, address)
        intra[address] = {"fixture_sha256": digest(path), **metadata}
    require(intra[INTRA]["fixture_sha256"] == prior["first_intra_vector_sha256"], "complete oracle changed first VCL7 intra fixture")
    records_path, stock_path = (args.output / name for name in (RECORDS, STOCK))
    records_path.write_text(json.dumps(records, separators=(",", ":")) + "\n")
    with stock_path.open("xb") as output:
        for planes in all_stock:
            output.write(b"".join(planes))
    result = {"schema": "hawkeye-sony-original-vcl7-complete-source-v1", "source_au": 4, "source_vcl": 7, "native_span": [START, LAST],
              "prefix_oracle_sha256": digest(HERE / PRIOR), "original_cabac_payload_sha256": header["cabac_payload_sha256"],
              "whole_slice_cabac_and_reference_trace_sha256": header["cabac_and_reference_trace_sha256"],
              "ffmpeg_source_taps_sha256": taps, "private_records_sha256": digest(records_path),
              "joined_stock_macroblock_order_i420_sha256": digest(stock_path),
              "joined_stock_macroblock_order_i420_bytes": stock_path.stat().st_size,
              "stock_full_au4_sha256": native["pictures"][0]["stock_i420_sha256"],
              "stock_ffmpeg_sha256": digest(Path(ffmpeg)), "native_L1_macroblocks": l1, "native_intra": intra,
              "native_positive_termination": [*header["native_positive_terminate"], header["cabac_payload_bytes"]]}
    (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
    print(f"sealed complete VCL7, exact second intra MB{SECOND_INTRA} and positive MB{LAST}", flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "output", "reference", "fixture", "headers"):
        parser.add_argument(name, type=lambda argument: Path(argument).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    run(parser.parse_args())
