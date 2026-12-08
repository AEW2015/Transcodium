#!/usr/bin/env python3
"""Replay all native 4x4 residuals in the third Sony AU3 P VCL through its terminator."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
TX4 = HERE.parent / "p_inter_luma4"
sys.path.insert(0, str(TX4))
import test_sony_p_inter_luma4 as tx4
from probe_p_third_slice import probe
from stage_complete_inter_luma4_slice import stage_driver

BASE, RASTER, RESTART = tx4.BASE, tx4.RASTER, tx4.RESTART
FIRST, FIRST_TX4, LAST = 7920, 8674, 11999
RIGHT4, BOTTOM4 = (5, 7, 13, 15), (10, 11, 14, 15)


def extend_sources(work, sources):
    sources = tx4.extend_sources(work, sources)
    stage_driver(work)
    return sources


def luma4_case(parsed, stock, address, terminal):
    stages, levels, updates, motions, pixels, kinds, _, subparts = parsed
    kind = kinds[address]
    type_code, partitions = RASTER.SHAPES[kind]
    if kind == "P_8x8":
        BASE.require(all(subparts[address, part] == "8x8" for part in range(4)), "unexpected small native P subpartition")
    boundary = {phase: stages[3, address, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "qp", "residual", "terminate")}
    cbp, transform = boundary["cbp"][3], boundary["tx"][3]
    BASE.require(cbp & 15 and not transform and not boundary["skip"][3] and bool(boundary["terminate"][3]) == terminal,
                 "expected native coded inter luma 4x4")
    motion = []
    for part in partitions:
        _, _, predicted_x, predicted_y, dx, dy = motions[3, address, 0, part]
        motion.append((dx, dy, predicted_x + dx, predicted_y + dy))
    motion.extend([(0, 0, 0, 0)] * (4 - len(motion)))
    masks = [0]*16
    block_levels = [[0]*64 for _ in masks]
    scan = BASE.zigzag(4)
    native_levels = levels[3, address]
    for (_, category, block, scan_index), level in native_levels.items():
        if category == 2:
            masks[block] |= 1 << scan_index
            block_levels[block][scan[scan_index]] = level
    luma = [(int(bool(mask)), mask, *coefficients) for mask, coefficients in zip(masks, block_levels, strict=True)]
    chroma = BASE.block_references({key: value for key, value in native_levels.items() if key[1] != 2}, 3, cbp & 0x30)[4:]
    pred = [pixels[3, address, "PRED", plane] for plane in range(3)]
    recon = [pixels[3, address, "RECON", plane] for plane in range(3)]
    BASE.require(b"".join(recon) == RASTER.stock_macroblock(stock, address), "stock 4x4 reconstruction differs")
    return {"name": kind, "mb_type": type_code, "boundaries": boundary, "cbp": cbp, "transform": 0,
            "motion": motion, "pred": pred, "recon": recon, "updates": updates[3, address], "blocks": luma + chroma}


def has_luma4(case):
    return bool(case["cbp"] & 15 and not case["transform"])


def edge_flags(case, edge):
    if case is None:
        return 0
    if has_luma4(case):
        positions = RIGHT4 if edge == "right" else BOTTOM4
        return sum(case["blocks"][block][0] << bit for bit, block in enumerate(positions))
    groups = (1, 3) if edge == "right" else (2, 3)
    return sum(3 << (2*bit) for bit, group in enumerate(groups) if case["cbp"] & (1 << group))


def write_vectors(work, args, manifest, source, cases, first_row):
    rbsp = BASE.row.original_nal(args.fixture, manifest, {"au": 3, "first_mb": FIRST})
    cabac_start = source["cabac_rbsp_byte_offset"]
    raw = rbsp[cabac_start:]
    BASE.require(sha256(raw).hexdigest() == source["cabac_payload_sha256"], "source VCL payload changed")
    original, cabac = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row, LAST+1,
                                     start=FIRST, slice_payload=raw)
    BASE.require(cabac == raw and cases[LAST]["boundaries"]["terminate"][3] == 1,
                 "complete native VCL payload or positive terminal changed")
    entries = BASE.expected_from_trace(args.headers)[source["pps_id"]][2]
    matrix = sorted((position,value) for category, _, position, value in entries if category == 3)
    BASE.require([position for position,_ in matrix] == list(range(16)), "missing source inter luma 4x4 matrix")
    weights = bytes(value for _, value in matrix)
    target = work/"private-p-third-slice-vectors.txt"
    edge_checks = {"left_tx4_reads": 0, "above_tx4_reads": 0, "left_tx4_to_tx4": 0, "above_tx4_to_tx4": 0}
    with original.open() as reader, target.open("x") as writer:
        for address in range(FIRST,LAST+1):
            case = cases[address]
            left = cases[address-1] if address % 240 else None
            above = cases[address-240] if address >= FIRST + 240 else None
            if left and has_luma4(left):
                edge_checks["left_tx4_reads"] += 1
                if has_luma4(case):
                    edge_checks["left_tx4_to_tx4"] += 1
            if above and has_luma4(above):
                edge_checks["above_tx4_reads"] += 1
                if has_luma4(case):
                    edge_checks["above_tx4_to_tx4"] += 1
            for _ in range(7 + len(case["updates"])):
                writer.write(next(reader))
            fields = next(reader).split()
            BASE.require(len(fields) == 5 and list(map(len,fields[1:])) == [128,32,32,768],
                         "unexpected native vector payload record")
            fields.insert(2, weights.hex())
            writer.write(" ".join(fields) + "\n")
            for _ in case["blocks"]:
                writer.write(next(reader))
            writer.write(next(reader).rstrip("\n") + f" {int(address == FIRST)} {int(address == LAST)} "
                         f"{edge_flags(left,'right')} {edge_flags(above,'bottom')}\n")
        BASE.require(not reader.read(1), "trailing native vector data")
    original.unlink()
    BASE.require(edge_checks["left_tx4_reads"] > 0 and edge_checks["above_tx4_reads"] > 0,
                 "expected actual successors of native 4x4 luma blocks")
    return target, cabac, weights, edge_checks


def extend_sources(work, sources):
    sources = tx4.extend_sources(work, sources)
    stage_driver(work)
    return sources


def measure(work, executable, args, vectors, cases, native, restart_control, tx4_control):
    observations = []
    expected = (*cases[LAST]["boundaries"]["terminate"][:4], len(native), 0)
    for gap, prefix, target in zip((0,3), restart_control["observations"], tx4_control["observations"], strict=True):
        report = work/f"gaps-{gap}.log"
        with report.open("w") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap)], stdout=stream, check=True, timeout=720)
        lines = report.read_text().splitlines()
        BASE.require(lines[0] == "NATIVE_RESTART 7920 0 33 0 0 9 510 137" and
                     lines[-1] == "NATIVE_TERMINATE " + " ".join(map(str,expected)),
                     "slice start or positive terminate did not match the original VCL")
        records = [tuple(map(int,line.split())) for line in lines[1:-1]]
        BASE.require(len(records) == LAST - FIRST + 1 and all(r[:3] == (3,address,384)
                     for address,r in enumerate(records,FIRST)), "native third slice was not fully reconstructed")
        for column,key in ((3,"motion_context_commits"),(4,"reference_fetches"),(5,"clamped_reference_fetches"),
                           (6,"syntax_context_commits"),(11,"model_cycles")):
            BASE.require(sum(r[column] for r in records[:FIRST_TX4 - FIRST]) == prefix["inter_metrics_by_slice"][2][key],
                         "sealed native third-slice prefix metrics changed")
        first = records[FIRST_TX4 - FIRST]
        BASE.require(first[4] == target["target_reference_reads"] and first[6] == target["target_header_residual_context_commits"]
                     and first[11] == target["target_model_cycles"], "sealed first native tx4 result changed")
        observations.append({"configured_gap_cycles":gap, "native_macroblocks_verified":len(records),
                             "reconstructed_samples_matched":384*len(records), "predictor_samples_matched":384*len(records),
                             "coded_inter_luma4_macroblocks_verified":sum(has_luma4(case) for case in cases[FIRST:]),
                             "reference_reads":sum(row[4] for row in records), "model_cycles":sum(row[-1] for row in records),
                             "positive_terminate_arithmetic_and_bin":expected[:4], "full_payload_bytes_accepted":len(native)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference"):
        parser.add_argument(name,type=lambda value:Path(value).resolve())
    oracle_option = parser.add_mutually_exclusive_group(required=True)
    oracle_option.add_argument("--oracle-work", type=lambda value:Path(value).resolve())
    oracle_option.add_argument("--ffmpeg-archive", type=lambda value:Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700,parents=True)
    inventory_path = RESTART/"sony-p-picture-vcl-inventory.json"
    restart_path = RESTART/"sony-p-slice-restart.json"
    tx4_path = TX4/"sony-p-inter-luma4-mb8674.json"
    inventory, restart_control, tx4_control = (json.loads(path.read_text()) for path in (inventory_path,restart_path,tx4_path))
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture/"packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    if args.oracle_work is None:
        args.oracle_work = work/"oracle"
        args.oracle_work.mkdir()
        probe(args.oracle_work,args.ffmpeg_archive,args.prefix)
    oracle = json.loads((args.oracle_work/"oracle-source.json").read_text())
    for key in ("ffmpeg_archive_sha256","native_prefix_sha256"):
        BASE.require(oracle[key] == inventory["stock_oracle"][key], f"native oracle changed {key}")
    log = args.oracle_work/"p-raster-probe.log"
    parsed = RASTER.parse_source(log)
    stock = RASTER.stock_rows(args.ffmpeg,args.prefix,manifest,(LAST+1)//240)
    current_slice = inventory["slices"][2]
    ext = [record["address"] for record in current_slice["outside_current_geometry"]]
    BASE.require(ext[0] == FIRST_TX4 and len(ext) == 21 and not current_slice["intra_macroblocks"], "expected the original third VCL inventory")
    cursor = FIRST
    cases = [None]*FIRST
    for address in ext:
        cases.extend(RASTER.source_cases(log,stock,address,start=cursor,parsed=parsed))
        cases.append(luma4_case(parsed,stock,address,address==LAST))
        cursor = address+1
    cases.extend(RASTER.source_cases(log,stock,LAST+1,start=cursor,terminating_address=LAST,parsed=parsed))
    original_case, first_tx4 = tx4.target_case(parsed,stock)
    BASE.require(cases[FIRST_TX4] == original_case and json.loads(json.dumps(first_tx4)) == tx4_control["target"],
                 "original MB8674 source proof changed")
    del parsed,stock
    vectors, native, weights, checks = write_vectors(work,args,manifest,current_slice,cases,first_row)
    BASE.require(sha256(native[:tx4_control["cabac_window_bytes"]]).hexdigest() == tx4_control["cabac_window_sha256"],
                 "sealed original tx4 CABAC byte window changed")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work,verilator,first_row["compiled_sources_sha256"],LAST+1,extend_sources=extend_sources)
    observations = measure(work,executable,args,vectors,cases,native,restart_control,tx4_control)
    output = {
        "schema":"hawkeye-sony-native-full-third-p-slice-v1","result":"PASS","verified_access_unit":3,
        "slice_index":2,"first_macroblock":FIRST,"last_macroblock":LAST,
        "native_vcl":current_slice,"stock_oracle":oracle,
        "sealed_picture_inventory_sha256":BASE.digest(inventory_path),"sealed_restart_sha256":BASE.digest(restart_path),
        "sealed_first_inter4_sha256":BASE.digest(tx4_path),"source_inter_luma4_scaling_list_sha256":sha256(weights).hexdigest(),
        "inter_luma4_macroblocks":ext,"effective_4x4_edge_carry_checks":checks,"stock_final_cabac":cases[LAST]["boundaries"],
        "observations":observations,"compiled_sources_sha256":compiled,
        "integration_sources_sha256":{name:BASE.digest(HERE/name) for name in
                                      ("test_sony_third_p_slice.py","probe_p_third_slice.py","stage_complete_inter_luma4_slice.py")}}
    receipt = work/"sony-p-complete-third-slice.json"
    receipt.write_text(json.dumps(output,indent=2)+"\n")
    print(receipt)


if __name__ == "__main__":
    main()
