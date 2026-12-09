#!/usr/bin/env python3
"""Replay live original VCL7 through its first intra and L1 Spatial Direct."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from probe_au4_vcl3 import probe
from probe_au4_vcl7_l1_direct import DIRECT, INTRA, INTRA_FILE, LAST, RECORDS, RESULT as SOURCE, START, STOCK
from replay_au4_packed_reference import HERE, MB_TAGS, build, digest, require, verified_inputs
from replay_au4_packed_schedules import RECON, SPARSE_CHROMA, WIDE_SCHEDULES, sparse_top
from replay_au4_vcl3_sparse import append_vectors
from replay_au4_vcl5_through_next_row import capture_intra
from replay_au4_vcl7_first_l1 import MOTION, RESULT as FIRST_L1
from stage_au4_vcl4_l0_grid import ADMISSION, ENTROPY
from stage_au4_vcl7_l1_direct import driver, entropy, motion, raster


RESULT = "sony-b-au4-vcl7-l1-direct-rtl.json"


def direct_candidates(item):
    all_lists = []
    for selected in range(2):
        candidates = [(ref, x, y) for list_id, _, ref, x, y in item["RASTER_DIRECT"] if list_id == selected]
        require(len(candidates) == 4 and all(ref in (0, -1, -2) for ref, _, _ in candidates), "original Direct has unexpected reference indices")
        all_lists.append(candidates)
    fallback = all_lists[0][2][0] == -2
    require(fallback == (all_lists[1][2][0] == -2), "source diagonal presence differs between lists")
    neighbors = []
    for index in (0, 1, 3 if fallback else 2):
        choices = [(list_id, *all_lists[list_id][index][1:]) for list_id in range(2) if all_lists[list_id][index][0] == 0]
        require(len(choices) <= 1, "source Direct neighbor has both lists active")
        neighbors.append((True, *choices[0]) if choices else (False, 0, 0, 0))
    return neighbors, fallback


def direct_motion(item):
    physical, fallback = direct_candidates(item)
    list_id = item["NEXT_GRID"][0][0]
    require({neighbor[1] for neighbor in physical if neighbor[0]} == {list_id},
            "source Direct uses a different family from the single-list raster candidates")
    neighbors = [(valid, x, y) for valid, _, x, y in physical]
    present = [(x, y) for valid, x, y in neighbors if valid]
    vector = present[0] if len(present) == 1 else tuple(sorted(each[axis] for each in neighbors)[1] for axis in (1, 2))
    colocated = item["COLOCATED"]
    zeroes = [not part[2] and not part[7] and part[8] == 0 and abs(part[9]) <= 1 and abs(part[10]) <= 1 for part in colocated]
    uniform = colocated[0][3] or not any(zeroes) or all(zeroes)
    require(uniform or vector == (0, 0), "original spatial Direct has nonuniform nonzero per-quadrant motion")
    zero = zeroes[0] if colocated[0][3] else all(zeroes)
    if zero:
        vector = (0, 0)
    return [(0, 0, *vector)], neighbors, fallback


def check_direct(path, expected, records):
    direct = [case["address"] for case in expected if case["direct"] and case["address"] >= START + 240]
    for line, address in zip(path.read_text().splitlines(), direct, strict=True):
        mb, *values, fallback = map(int, line.split())
        observed = []
        for part in range(3):
            valid, list_l1, x, y = values[4 * part:4 * part + 4]
            observed.append((bool(valid), list_l1 if valid else 0, x if valid else 0, y if valid else 0))
        source, diagonal = direct_candidates(records[str(address)])
        require(mb == address and observed == source and bool(fallback) == diagonal, f"typed raster Direct neighbors differ at MB{address}")
    return len(direct)


def replay(args, model, schedule, records, expected, stock, intra, prior, source):
    name, syntax, prediction, reference, ordered = schedule
    out = args.output / name
    out.mkdir(mode=0o700)
    log, capture = out / "model.log", out / "decoded-vcl7-l1-direct-macroblocks.i420"
    with log.open("xb") as stream:
        result = subprocess.run([model, args.au0, args.au3, str(syntax), args.output / "private-vectors.txt",
                                 args.output / "private-colocated.txt", str(LAST + 1), capture, str(prediction),
                                 str(reference), str(int(ordered)), intra], cwd=out, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    lines = log.read_bytes().splitlines()
    require(result.returncode == 0, lines[-1].decode() if lines else "VCL7 L1 Direct replay failed")
    prior_path = args.first_l1 / name / log.name
    require(digest(prior_path) == prior["verilator_log_sha256"] and
            lines[:len(prefix := prior_path.read_bytes().splitlines()[:-2])] == prefix,
            "VCL7 L1 Direct changed the exact previously verified coded L1 prefix")
    with capture.open("rb") as stream:
        require(sha256(stream.read((27572 - START + 1) * 384)).hexdigest() == prior["stock_matched_i420_sha256"],
                "earlier genuine coded L1 reconstruction changed")
    require(digest(capture) == digest(stock) and capture.stat().st_size == (LAST - START + 1) * 384,
            "VCL7 original inter/intra capture differs from independent stock")
    direct = check_direct(out / "au4-raster-direct.log", expected, records)
    event = {}
    for tag in ("VCL_START", "INTER_PREFIX", "INTRA", "INTRA_EDGES", "INTRA_PREFIX",
                "FIRST_ROW_END 27814", "FIRST_ROW_END 27816", "PACKED_PEAK_CREDITS", "VCL_TOTAL"):
        fields, = [list(map(int, line.split()[1:])) for line in lines if line.startswith(tag.encode() + b" ")]
        event[tag] = fields
    l1 = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"L1_READ ")]
    require([item[0] for item in l1] == source["native_L1_macroblocks"] and
            all(item[1] == 0x3124 and item[2] > 0 for item in l1), "real AU3 handle or packed reference service differs")
    for address, _, _, x, y in l1:
        require(records[str(address)]["NEXT_GRID"][0][4:] == [x, y], f"first partition AU3 motion changed at MB{address}")
    readbacks = [list(map(int, line.split()[1:])) for line in lines if line.startswith(b"INTRA_READBACK ")]
    require(event["INTRA"][:4] == [INTRA, 384, 14, 75] and event["INTRA_EDGES"] == [INTRA, 64] and
            readbacks == [[INTRA + 1, 32], [LAST, 32]], "first original VCL7 intra or neighbor publication differs")
    macroblocks = [fields for line in lines if (fields := line.split())[0] in MB_TAGS]
    require(len(macroblocks) == LAST - START and event["PACKED_PEAK_CREDITS"] == ([4] if ordered else [1]),
            "mixed-list VCL7 prefix or reference credit coverage differs")
    for address, tag in ((INTRA - 1, "INTER_PREFIX"), (INTRA, "INTRA_PREFIX"), (DIRECT, "FIRST_ROW_END 27814"), (LAST, "FIRST_ROW_END 27816")):
        phases = {name: values for name, *values in records[str(address)]["CABAC"]}
        require(event[tag][:5] == [address + 1, *phases["terminate"]], f"VCL7 arithmetic differs after MB{address}")
    print(f"{name}: original intra MB{INTRA} and AU3 Spatial Direct MB{DIRECT} match stock through MB{LAST}", flush=True)
    return {"checkpoints": event, "native_L1_fetches": l1, "intra_readbacks": readbacks,
            "raster_direct_candidates": direct, "aligned_reference_beats": sum(int(row[6]) for row in macroblocks),
            "stock_matched_i420_sha256": digest(capture), "verilator_log_sha256": digest(log)}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "oracle", "donor", "au0", "au3", "output", "fixture", "headers", "sparse_workers",
                 "source_oracle", "first_l1"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, _, donor = verified_inputs(args)
    native = json.loads(probe.SOURCE.read_text())
    header = native["pictures"][0]["slices"][6]
    source_path, prior_path = HERE / SOURCE, HERE / FIRST_L1
    source, previous = (json.loads(path.read_text()) for path in (source_path, prior_path))
    workers = tuple(args.sparse_workers / name for name in (RECON, SPARSE_CHROMA))
    require(all(digest(path) == previous["compiled_sources_sha256"][path.name] for path in workers), "sealed sparse workers changed")
    oracle = args.source_oracle
    records_path, stock, intra = (oracle / name for name in (RECORDS, STOCK, INTRA_FILE))
    require(digest(oracle / SOURCE) == digest(source_path) and digest(records_path) == source["private_records_sha256"] and
            digest(stock) == source["stock_macroblock_order_i420_sha256"] and digest(intra) == source["first_intra_vector_sha256"],
            "expected exact sealed native VCL7 source oracle")
    records = json.loads(records_path.read_text())
    args.output.mkdir(mode=0o700)
    expected = append_vectors(args, header, records, args.output / "private-vectors.txt", args.output / "private-colocated.txt",
                              START, LAST, complete_slice=False, omit_intra=True, allow_l1_extended=True, direct_motion=direct_motion)
    model, compiled = build(args, control, donor, driver=driver, top=sparse_top, raster=raster, extra_sources=(*workers, HERE / ADMISSION),
                            source_overrides=((ENTROPY, entropy), (MOTION, motion), ("b_intra_predict.inc", capture_intra)))
    require(all(value == previous["compiled_sources_sha256"][key] for key, value in compiled.items()
                if key not in {ENTROPY, MOTION, "au4_vcl_raster.inc", "sony_b_intra_tb.cpp", "b_intra_predict.inc"}),
            "original L1 Direct derivative changed unrelated decode RTL")
    receipt = {"schema": "hawkeye-sony-au4-vcl7-l1-direct-rtl-v1", "physical": False, "source_au": 4, "native_span": [START, LAST],
               "source_oracle_sha256": digest(source_path), "prior_coded_l1_rtl_sha256": digest(prior_path),
               "stock_macroblock_order_i420_sha256": digest(stock), "stock_macroblock_order_i420_bytes": stock.stat().st_size,
               "compiled_sources_sha256": compiled, "build_resources": (args.output / "rtl-build-resources.txt").read_text().strip(),
               "results": {}}
    for schedule in (WIDE_SCHEDULES[0], WIDE_SCHEDULES[-1]):
        name = schedule[0]
        receipt["results"][name] = replay(args, model, schedule, records, expected, stock, intra, previous["results"][name], source)
        (args.output / RESULT).write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
