#!/usr/bin/env python3
"""Regenerate the sealed Sony AU0 RTL capture with a fresh FFmpeg header trace."""

import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile

import test_sony_native_i_picture as native
from verify_sony_first_i_picture import SECTION, SOURCE_ARCHIVE_SHA256

sys.path.insert(0, str(native.HERE.parent))
from verify_i_mb_type import EPB, prefetch_size, reference


FIELD_BITS = re.compile(r"^\[trace_headers @ [^]]+\]\s+(\d+)\s+(\w+)\s+([01]+)\s+=\s+-?\d+$", re.M)
SEALED = native.HERE / "sony-native-i-picture.json"
TABLE_FILES = ("h264_cabac.c", "cabac.c", "mathtables.c")
row = native.row


def original_slice_starts(args, manifest, stock_picture, sealed):
    trace = args.headers.read_text()
    picture_headers = native.parse_headers(trace, manifest)[0]
    sections = SECTION.split(trace)
    au0_headers = []
    packets = 0
    for kind, body in zip(sections[1::2], sections[2::2], strict=True):
        if kind.startswith("Packet:"):
            packets += 1
            if packets == 2:
                break
        if kind == "Slice Header" and packets == 1:
            au0_headers.append(body)
    stream = (args.picture_reference_work / "au0.h264").read_bytes()
    nals = [nal for nal in stream.split(b"\x00\x00\x00\x01")[1:] if nal and (nal[0] & 31) == 5]
    starts = []
    for index, (body, (address, kind, qp, transform), nal, expected) in enumerate(
            zip(au0_headers, picture_headers, nals, sealed["native_slice_boundaries"], strict=True)):
        rbsp = EPB.sub(b"\x00\x00", nal[1:])
        fields = FIELD_BITS.findall(body)
        header = "".join(f"{value:08b}" for value in nal[:1] + rbsp[:24])
        end = 0
        for position, _, bits in fields:
            row.require(int(position) == end and header[end:end + len(bits)] == bits,
                        f"FFmpeg header trace differs from the source bits at MB {address}, bit {position}")
            end += len(bits)
        row.require(kind == 2 and transform == 1 and address == expected["first_mb"] and end > 8 and end % 8 == 0,
                    f"invalid native I-slice start at MB {address}")
        cabac_start = end // 8 - 1
        syntax, _, post_qp = reference(rbsp[cabac_start:64], qp, prediction=True, qp_delta=True)
        initial, mb_type, tx8 = syntax[:3]
        row.require(stock_picture[address][2] == (8 if tx8 else 4 if mb_type == 0 else 16),
                    f"source syntax differs from the independent FFmpeg entropy trace at MB {address}")
        consumed, _, cod_range, cod_offset = post_qp[5:]
        record = {"au": 0, "first_mb": address, "slice_qpy": qp, "cabac_bits_consumed": consumed,
                  "cod_range": cod_range, "cod_offset": cod_offset}
        prefix_end = cabac_start if index % 2 else prefetch_size(nal[1:65])
        starts.append((record, initial, cabac_start, rbsp[:prefix_end]))
    return starts


def verify_reference(args, pinned, manifest_path):
    work = args.picture_reference_work
    receipt = json.loads((work / "sony-first-i-picture.json").read_text())
    runtime_fields = {"stock_ffmpeg_sha256", "trace_headers_sha256"}
    row.require(receipt.keys() == pinned.keys() and
                all(receipt[key] == value for key, value in pinned.items() if key not in runtime_fields),
                "fresh independent FFmpeg receipt differs from the sealed source and pixel evidence")
    for name, expected in ((manifest_path, pinned["packet_manifest_sha256"]),
                           (args.headers, receipt["trace_headers_sha256"]),
                           (work / "au0.h264", pinned["annexb_sha256"]),
                           (work / "stock.i420", pinned["stock_and_instrumented_i420_sha256"]),
                           (work / "traced.i420", pinned["stock_and_instrumented_i420_sha256"]),
                           (work / "src/libavcodec/h264_slice.c", pinned["instrumented_decoder_source_sha256"]),
                           (args.archive, SOURCE_ARCHIVE_SHA256)):
        row.require(row.digest(name) == expected, f"incorrect replay input {name}")
    with tarfile.open(args.archive) as source:
        for name in TABLE_FILES:
            suffix = f"libavcodec/{name}"
            expected = source.extractfile(f"ffmpeg-8.0/{suffix}").read()
            row.require((work / "src" / suffix).read_bytes() == expected, f"pinned CABAC table source differs: {name}")
    return receipt


def write_proof(work, sealed, oracle, captures, filename):
    outcome = {**sealed, "sealed_native_rtl_receipt_sha256": row.digest(SEALED), "stock_oracle": oracle,
               "observations": [capture["observation"] for capture in captures],
               "rtl_captures": {str(capture["observation"]["gap_cycles"]): capture["file"] for capture in captures}}
    receipt = work / filename
    with receipt.open("x") as output:
        json.dump(outcome, output, indent=2)
        output.write("\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "picture_reference_work", "fixture", "headers", "archive"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    pinned = json.loads(row.PICTURE_REFERENCE.read_text())
    sealed = json.loads(SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    oracle = verify_reference(args, pinned, manifest_path)
    source_trace = native.exact_software_trace(args.picture_reference_work / "entropy.log", args.headers, manifest, pinned)
    starts = original_slice_starts(args, manifest, source_trace, sealed)
    work.mkdir(mode=0o700, parents=True)
    (work / "src").symlink_to((args.picture_reference_work / "src").resolve(), target_is_directory=True)
    private, slices = native.vectors(args, work, manifest, pinned, source_trace, starts)
    row.require(slices == sealed["native_slice_boundaries"], "source CABAC boundaries or stock samples differ from the sealed RTL run")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    binary, compiled = native.build(work, verilator, max(entry["macroblocks"] for entry in slices), jobs=1)
    row.require(compiled == sealed["rtl_sources_sha256"], "compiled RTL and driver sources differ from the sealed run")
    captures = []
    for expected in sealed["observations"]:
        gap = expected["gap_cycles"]
        observation = native.run(binary, private, work, gap, slices, sealed["stock_i420_sha256"])
        row.require(observation == expected, f"RTL observation differs from the sealed run with gap {gap}")
        capture = work / f"rtl-gaps-{gap}.i420"
        captures.append({"file": capture.name, "observation": observation})
        write_proof(work, sealed, oracle, [captures[-1]], f"sony-native-i-picture-reproduction-gap-{gap}.json")
        print(f"{capture}: {observation['reconstructed_i420_sha256']}", flush=True)
    receipt = write_proof(work, sealed, oracle, captures, "sony-native-i-picture-reproduction.json")
    print(receipt)


if __name__ == "__main__":
    main()
