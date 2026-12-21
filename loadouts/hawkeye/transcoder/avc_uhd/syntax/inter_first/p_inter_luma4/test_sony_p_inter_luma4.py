#!/usr/bin/env python3
"""Replay the third Sony P slice through its first coded inter luma 4x4 macroblock."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RESTART = HERE.parent / "p_slice_restart"
sys.path.insert(0, str(RESTART))
import test_sony_p_slice_restart as restart
from stage_inter_luma4 import stage_driver, stage_entropy, stage_reconstruction, stage_tail, stage_top

BASE, RASTER = restart.BASE, restart.RASTER
FIRST, TARGET = 7920, 8674


def extend_sources(work, sources):
    sources = restart.extend_sources(work, sources)
    stage_tail(work / "avc_cabac_p_raster_inter_tail.sv")
    stage_entropy(work / "pb_p_raster_replay_top.sv")
    stage_top(work / "sony_p_raster_tb.sv")
    stage_driver(work)
    sources = [stage_reconstruction(path, work) if path.name == "avc_uhd_inter_transform8_reconstruct.sv" else path
               for path in sources]
    return sources + [BASE.AVC / "residual" / name for name in ("avc_cabac_inter_luma4.sv", "avc_cabac_i16_dc_map.sv")] + [
        HERE.parent / "reconstruct" / "avc_uhd_inter_luma4_reconstruct.sv", *sorted(HERE.glob("*.sv"))]


def target_case(parsed, stock):
    stages, levels, updates, motions, pixels, types, *_ = parsed
    address = TARGET
    name = types[address]
    type_code, partitions = RASTER.SHAPES[name]
    boundaries = {phase: stages[3, address, phase] for phase in ("skip", "type", "mvd", "cbp", "tx", "qp", "residual", "terminate")}
    cbp, transform = boundaries["cbp"][3], boundaries["tx"][3]
    BASE.require((name, cbp, transform, boundaries["qp"][3:]) == ("P_L0_L0_16x8", 47, 0, (19,-5)),
                 "expected the original first coded inter luma 4x4")
    motion = []
    for part in partitions:
        _, _, pred_x, pred_y, dx, dy = motions[3, address, 0, part]
        motion.append((dx, dy, pred_x + dx, pred_y + dy))
    motion.extend([(0,0,0,0)] * (4-len(motion)))
    levels_by_block = [[0]*64 for _ in range(16)]
    mask = [0]*16
    zigzag = BASE.zigzag(4)
    coefficients = levels[3, address]
    for (_, category, block, scan), level in coefficients.items():
        if category == 2:
            levels_by_block[block][zigzag[scan]] = level
            mask[block] |= 1 << scan
    luma = [(int(bool(bits)), bits, *values) for bits, values in zip(mask, levels_by_block, strict=True)]
    chroma_input = {key: value for key, value in coefficients.items() if key[1] != 2}
    chroma = BASE.block_references(chroma_input, 3, cbp & 0x30)[4:]
    pred = [pixels[3, address, "PRED", plane] for plane in range(3)]
    recon = [pixels[3, address, "RECON", plane] for plane in range(3)]
    BASE.require(b"".join(recon) == RASTER.stock_macroblock(stock, address), "instrumented output changed at coded inter 4x4")
    case = {"name": name, "mb_type": type_code, "boundaries": boundaries, "cbp": cbp, "transform": transform,
            "motion": motion, "pred": pred, "recon": recon, "updates": updates[3, address], "blocks": luma + chroma}
    evidence = {"address": address, "xy": [address%240, address//240], "type": name,
                "stock_cabac_checkpoints": boundaries, "luma_nonzero_levels": [[*k[2:],n] for k,n in sorted(coefficients.items()) if k[1] == 2],
                "expected_left_cbf": [0]*4, "expected_top_cbf": [1]*4,
                "predictor_sha256": sha256(b"".join(pred)).hexdigest(), "reconstruction_sha256": sha256(b"".join(recon)).hexdigest()}
    return case, evidence


def fixtures(work, args, manifest, inventory, cases, first_row):
    item = inventory["slices"][2]
    native = BASE.row.original_nal(args.fixture, manifest, {"au": 3, "first_mb": FIRST})[item["cabac_rbsp_byte_offset"]:]
    BASE.require(sha256(native).hexdigest() == item["cabac_payload_sha256"], "native VCL changed")
    base, payload = RASTER.vectors(work, args.fixture, manifest, args.headers, cases, first_row,
                                    TARGET + 1, start=FIRST, slice_payload=native)
    entries = BASE.expected_from_trace(args.headers)[item["pps_id"]][2]
    luma4 = sorted((position, value) for matrix, _, position, value in entries if matrix == 3)
    BASE.require([position for position,_ in luma4] == list(range(16)), "missing original inter luma 4x4 weights")
    weights = bytes(value for _, value in luma4)
    rewritten = work / "private-p-inter-luma4-vectors.txt"
    count = 0
    with base.open() as reader, rewritten.open("x") as writer:
        for line in reader:
            fields = line.split()
            if len(fields) == 5 and list(map(len, fields[1:])) == [128,32,32,768]:
                fields.insert(2, weights.hex())
                line = " ".join(fields) + "\n"
                count += 1
            writer.write(line)
    BASE.require(count == TARGET - FIRST + 1, "per-macroblock scaling list records differ")
    base.unlink()
    return rewritten, payload, weights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    inventory_path = RESTART / "sony-p-picture-vcl-inventory.json"
    sealed_path = RESTART / "sony-p-slice-restart.json"
    picture, sealed = (json.loads(path.read_text()) for path in (inventory_path, sealed_path))
    oracle = json.loads((args.oracle_work/"oracle-source.json").read_text())
    BASE.require(oracle == picture["stock_oracle"] and sealed["first_unsupported_source_macroblock"]["address"] == TARGET,
                 "expected the sealed native picture oracle and first inter 4x4 boundary")
    first_row = json.loads(RASTER.FIRST_ROW.read_text())
    origin = json.loads(RASTER.SPLIT.toprow.SEALED.read_text())
    manifest_path = args.fixture/"packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    BASE.require(BASE.digest(manifest_path) == origin["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == origin["native_reference_i420_sha256"] and
                 BASE.digest(args.prefix) == origin["stock_oracle"]["native_prefix_sha256"], "expected verified original inputs")
    log = args.oracle_work/"p-raster-probe.log"
    stock = RASTER.stock_rows(args.ffmpeg, args.prefix, manifest, TARGET//240+1)
    parsed = RASTER.parse_source(log)
    cases = [None]*FIRST + RASTER.source_cases(log, stock, TARGET, start=FIRST, parsed=parsed)
    actual, evidence = target_case(parsed, stock)
    cases.append(actual)
    del stock, parsed
    vectors, cabac, weights = fixtures(work, args, manifest, picture, cases, first_row)
    previous_window = sealed["native_windows"][2]
    BASE.require(sha256(cabac[:previous_window["verified_cabac_payload_bytes"]]).hexdigest() ==
                 previous_window["verified_cabac_payload_sha256"], "sealed VCL prefix changed")
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = RASTER.build(work, verilator, first_row["compiled_sources_sha256"], TARGET+1,
                                        extend_sources=extend_sources)
    observations = []
    for gap, prefix in zip((0,3), sealed["observations"], strict=True):
        file = work/f"gaps-{gap}.log"
        with file.open("w") as stream:
            subprocess.run([executable, args.reference, vectors, str(gap)], stdout=stream, check=True, timeout=300)
        lines = file.read_text().splitlines()
        BASE.require(lines[0] == "NATIVE_RESTART 7920 0 33 0 0 9 510 137", "native slice start changed")
        records = [tuple(map(int, line.split())) for line in lines[1:]]
        BASE.require(len(records) == TARGET - FIRST + 1 and all(r[:3] == (3,i,384) for i,r in enumerate(records,FIRST)),
                     "native P 4x4 reconstruction window incomplete")
        for column, key in ((3,"motion_context_commits"), (4,"reference_fetches"), (5,"clamped_reference_fetches"),
                            (6,"syntax_context_commits"), (11,"model_cycles")):
            BASE.require(sum(r[column] for r in records[:-1]) == prefix["inter_metrics_by_slice"][2][key],
                         "sealed native third-slice prefix counters changed")
        last = records[-1]
        observations.append({"configured_gap_cycles":gap,"native_first_mb":FIRST,"native_last_mb":TARGET,
                             "native_macroblocks_matched":len(records),"target_predicted_samples_matched":384,
                             "target_reconstructed_samples_matched":384,"target_residual_slots_matched":26,
                             "target_reference_reads":last[4],"target_mv_context_commits":last[3],
                             "target_header_residual_context_commits":last[6],"target_model_cycles":last[11]})
    receipt = {"schema":"hawkeye-sony-native-p-inter4-v1","result":"PASS","verified_access_unit":3,
               "sealed_restart_receipt_sha256":BASE.digest(sealed_path),"stock_oracle":oracle,
               "cabac_window_bytes":len(cabac),"cabac_window_sha256":sha256(cabac).hexdigest(),
               "inter_luma4_scaling_list_sha256":sha256(weights).hexdigest(),"target":evidence,
               "observations":observations,"compiled_sources_sha256":compiled,
               "integration_sources_sha256":{name:BASE.digest(HERE/name) for name in
                                             ("test_sony_p_inter_luma4.py","stage_inter_luma4.py")}}
    output = work/"sony-p-inter-luma4-mb8674.json"
    output.write_text(json.dumps(receipt,indent=2)+"\n")
    print(output)


if __name__ == "__main__":
    main()
