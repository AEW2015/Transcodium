#!/usr/bin/env python3
"""Reconstruct original Sony AU3 in one RTL instance and emit the UHD I420 raster."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REMAINING = HERE.parent / "p_inter_luma4_remaining"
sys.path.insert(0, str(REMAINING))
import test_sony_remaining_p_slice as remaining
from summarize_sony_p_picture import INVENTORY, summarize
from stage_picture import stage_driver

BASE, RASTER = remaining.BASE, remaining.RASTER
restart = remaining.third.tx4.restart
ROWS = 135
MACROBLOCKS = 240 * ROWS
PLANES = (("y", 3840 * 2160), ("cb", 1920 * 1080), ("cr", 1920 * 1080))
INTEGRATION = ("test_sony_p_same_instance.py", "stage_picture.py", "picture_raster.inc")


def extend_sources(work, sources):
    sources = remaining.extend_sources(work, sources)
    stage_driver(work)
    return sources


def original_early_intra(args, work, log, text, parsed, stock, index, earlier_weights):
    if index == 0:
        prefix = json.loads((restart.RESUME / "sony-p-intra-resume-through-mb2697.json").read_text())
        first = restart.HANDOFF.private_target(work, log, stock, ROWS, args.headers)
        coded = restart.adjacent.chroma.private_target(work, log, stock, ROWS, args.headers, prefix)
        adjoining = restart.adjacent.adjacent_target(work, log, stock, ROWS, coded[0])
        last = restart.full.final_intra_target(work, log, stock, ROWS, coded[0])
        return (first, coded, adjoining, last), coded[0]
    candidates = tuple(restart.later_intra_vector(work, address, text, parsed, stock, ROWS, earlier_weights)
                       for address in restart.SECOND_INTRA)
    return candidates, earlier_weights


def compact_slice(path, picture, source, cases):
    """Write the VCL byte stream once at its slice start and keep each macroblock oracle."""
    first = source["first_mb"]
    intra = {entry["address"] for entry in source["intra_macroblocks"]}
    with path.open() as records:
        for address in range(first, source["last_mb"] + 1):
            if address in intra:
                continue
            case = cases[address]
            for _ in range(1 + len(case["updates"])):
                picture.write(next(records))
            byte_count, separator, header = next(records).partition(" ")
            picture.write((byte_count if address == first else "0") + separator + header)
            for _ in range(5):
                picture.write(next(records))
            payload, _, scales_and_pixels = next(records).partition(" ")
            BASE.require(len(payload) == 2 * int(byte_count), "native VCL payload length differs")
            picture.write(payload + " " + scales_and_pixels if address == first else scales_and_pixels)
            for _ in range(1 + len(case["blocks"])):
                picture.write(next(records))
        BASE.require(not records.read(1), "unexpected trailing native slice vector")


def fixtures(work, args, manifest, slices, stock, first_row):
    vectors = work / "private-p-picture-vectors.txt"
    intra_paths = []
    earlier_weights = None
    with vectors.open("x") as picture:
        for index, source in enumerate(slices):
            first, last = source["first_mb"], source["last_mb"]
            private = work / f"vcl-{index}"
            private.mkdir(mode=0o700)
            log = remaining.source_log(args.oracle_work, private, first, last)
            if index == 0:
                with (args.oracle_work / "p-raster-probe.log").open("rb") as reader, log.open("ab") as writer:
                    for line in reader:
                        if b"HAWKEYE_P_I8 " in line:
                            writer.write(line)
            parsed = RASTER.parse_source(log)
            text = log.read_text()
            weights = remaining.scaling_lists(args.headers, source["pps_id"])
            if index < 2:
                intra_fixtures, earlier_weights = original_early_intra(
                    args, private, log, text, parsed, stock, index, earlier_weights)
            else:
                intra_fixtures = [remaining.intra_vector(private, parsed, text, stock, ROWS, entry["address"], first, weights)
                                  for entry in source["intra_macroblocks"]]
            intra = {evidence["address"]: evidence["stock_cabac_checkpoints" if index >= 2 else
                                                  "source_cabac_checkpoints"]["cbp"][3]
                     for _, evidence in intra_fixtures}
            intra_paths.extend(path for path, _ in intra_fixtures)
            BASE.require(set(intra) == {entry["address"] for entry in source["intra_macroblocks"]},
                         f"native VCL {index} embedded intra inventory differs")
            luma4 = {entry["address"] for entry in source["outside_current_geometry"]}
            cases = [None] * first
            cursor = first
            for address in sorted(luma4 | intra.keys()):
                cases.extend(RASTER.source_cases(log, stock, address, start=cursor, parsed=parsed))
                if address in intra:
                    cases.append({"name": "I_8x8", "cbp": intra[address], "transform": 1})
                else:
                    cases.append(remaining.third.luma4_case(parsed, stock, address, address == last))
                cursor = address + 1
            cases.extend(RASTER.source_cases(log, stock, last + 1, start=cursor, terminating_address=last, parsed=parsed))
            native_vectors, _, _ = remaining.write_vectors(private, args, manifest, source, cases, first_row, weights)
            compact_slice(native_vectors, picture, source, cases)
            native_vectors.unlink()
            del parsed, text, cases
            print(f"VCL {index} vectors ready through MB{last}", flush=True)
    return vectors, intra_paths


def plane_hashes(surface):
    result = {}
    start = 0
    for name, size in PLANES:
        result[name] = sha256(surface[start:start + size]).hexdigest()
        start += size
    return result


def check_run(log, slices, control):
    next_address = 0
    starts, ends, intra, committed = [], [], {}, {}
    metrics = Counter()
    with log.open() as observations:
        for line in observations:
            tag, *fields = line.split()
            data = tuple(map(int, fields))
            if tag == "NATIVE_RESTART":
                starts.append(data)
                continue
            if tag == "NATIVE_TERMINATE":
                ends.append((next_address - 1, *data))
                continue
            if tag == "INTRA_EDGES":
                address, samples = data
                committed[address] = samples
                continue
            if tag == "INTRA":
                address, pixels, blocks, _, stalls, cycles = data
                BASE.require(blocks == 14, "unexpected intra residual coverage")
                intra[address] = {"pixel_stall_cycles": stalls, "model_cycles": cycles}
            else:
                address, pixels, _, reads, _, _, _, _, _, _, cycles = data
                BASE.require(int(tag) == 3, "unexpected source access unit")
                metrics.update(reference_reads=reads, inter_model_cycles=cycles)
            BASE.require(address == next_address and pixels == 384, f"incomplete reconstructed MB{next_address}")
            next_address += 1
    expected_starts = [(s["first_mb"], 0, s["first_mb_y"], 0, 0, 9, 510, s["initial_cabac_offset"]) for s in slices]
    expected_ends = [(s["last_mb"], *v["positive_terminate_bits_range_offset_bin"], v["cabac_payload_bytes_accepted"])
                     for s, v in zip(slices, control["slices"], strict=True)]
    source_intra = {e["address"] for s in slices for e in s["intra_macroblocks"]}
    BASE.require(starts == expected_starts and [end[:-1] for end in ends] == expected_ends,
                 "native VCL arithmetic, CABAC drain, or restart neighbors differ")
    BASE.require(next_address == MACROBLOCKS and set(intra) == source_intra and
                 committed == {address: 64 for address in source_intra if address != 1023} and ends[-1][-1] == 608,
                 "incomplete macroblock raster or intra edge publication")
    BASE.require(metrics["reference_reads"] == control["reference_reads"], "original-pixel reference fetch count differs")
    return {"native_macroblocks_verified": next_address, "native_vcl_start_checkpoints": starts,
            "native_vcl_terminate_checkpoints": ends, "intra": intra, "intra_committed_edges": committed,
            "reference_and_cycle_metrics": dict(metrics)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    oracle = parser.add_mutually_exclusive_group(required=True)
    oracle.add_argument("--oracle-work", type=lambda value: Path(value).resolve())
    oracle.add_argument("--ffmpeg-archive", type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--phase", choices=("all", "prepare", "replay"), default="all")
    args = parser.parse_args()
    aggregate = summarize() if args.phase != "prepare" else None
    work = args.work
    if args.phase != "replay":
        work.mkdir(mode=0o700, parents=True)
    inventory = json.loads(INVENTORY.read_text())
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == inventory["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    if args.oracle_work is None:
        args.oracle_work = work / "oracle"
        if args.phase != "replay":
            args.oracle_work.mkdir()
            remaining.probe(args.oracle_work, args.ffmpeg_archive, args.prefix)
    oracle_source = json.loads((args.oracle_work / "oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
        BASE.require(oracle_source[key] == inventory["stock_oracle"][key], f"original oracle changed {key}")
    integration = {name: BASE.digest(HERE / name) for name in INTEGRATION}
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, ROWS)
    preparation = work / "private-preparation.json"
    if args.phase == "replay":
        prepared = json.loads(preparation.read_text())
        BASE.require(prepared["integration_sources_sha256"] == integration and
                     prepared["source_inventory_sha256"] == BASE.digest(INVENTORY), "prepared picture sources differ")
        for name, checksum in prepared["private_files_sha256"].items():
            BASE.require(BASE.digest(work / name) == checksum, f"prepared private file changed: {name}")
        vectors = work / prepared["vectors"]
        intra_paths = [work / name for name in prepared["intra"]]
        executable = work / prepared["executable"]
        compiled = prepared["compiled_sources_sha256"]
    else:
        vectors, intra_paths = fixtures(work, args, manifest, inventory["slices"], stock, first_row)
        verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
        executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], MACROBLOCKS,
                                           extend_sources=extend_sources)
        prepared = {
            "vectors": str(vectors.relative_to(work)), "intra": [str(path.relative_to(work)) for path in intra_paths],
            "executable": str(executable.relative_to(work)), "source_inventory_sha256": BASE.digest(INVENTORY),
            "private_files_sha256": {str(path.relative_to(work)): BASE.digest(path) for path in (vectors, executable, *intra_paths)},
            "integration_sources_sha256": integration, "compiled_sources_sha256": compiled,
        }
        preparation.write_text(json.dumps(prepared, indent=2) + "\n")
        if args.phase == "prepare":
            print(preparation, flush=True)
            return
    observations = []
    for control in aggregate["observations"]:
        gap = control["configured_gap_cycles"]
        log = work / f"gaps-{gap}.log"
        surface = work / f"sony-au3-gap-{gap}.i420"
        with log.open("x") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap), surface, *intra_paths],
                           stdout=stream, check=True, timeout=5400)
        result = check_run(log, inventory["slices"], control)
        pixels = surface.read_bytes()
        BASE.require(pixels == stock and len(pixels) == 12441600, "assembled UHD I420 differs from independent stock decode")
        result.update(configured_gap_cycles=gap, visible_samples_matched=len(pixels), assembled_i420_sha256=BASE.digest(surface),
                      assembled_planes_sha256=plane_hashes(pixels))
        observations.append(result)
        (work / f"sony-p-same-instance-gap-{gap}.json").write_text(json.dumps(result, indent=2) + "\n")
        print(f"Gap {gap} assembled and matched {len(pixels)} I420 samples", flush=True)
    packet = manifest["packets"][3]
    receipt = {
        "schema": "hawkeye-sony-original-au3-same-instance-p-picture-v1", "result": "PASS", "access_unit": 3,
        "presentation_index": packet["display_index"], "source_pts": packet["pts"], "source_dts": packet["dts"],
        "source_time_base": manifest["time_base"], "source_camera_sha256": manifest["source_sha256"],
        "native_annexb_access_unit_sha256": packet["annexb_sha256"], "source_packet_manifest_sha256": BASE.digest(manifest_path),
        "source_inventory_sha256": BASE.digest(INVENTORY), "separate_vcl_receipts_sha256": aggregate["component_receipts_sha256"],
        "source_reference_au0_i420_sha256": BASE.digest(args.reference), "width": 3840, "height": 2160, "pixel_format": "i420",
        "native_slice_count": len(inventory["slices"]), "rtl_instance_count_per_run": 1,
        "vector_fixture_sha256": BASE.digest(vectors), "observations": observations, "compiled_sources_sha256": compiled,
        "integration_sources_sha256": integration,
    }
    path = work / "sony-p-same-instance-picture.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n")
    print(path, flush=True)


if __name__ == "__main__":
    main()
