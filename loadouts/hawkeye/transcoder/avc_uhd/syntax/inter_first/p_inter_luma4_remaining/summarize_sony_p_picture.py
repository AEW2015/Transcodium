#!/usr/bin/env python3
"""Verify and combine the canonical per-VCL proofs of the original Sony AU3 P picture."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
INVENTORY = HERE.parent / "p_slice_restart" / "sony-p-picture-vcl-inventory.json"
PROOFS = (
    HERE.parent / "p_full_slice" / "sony-full-first-p-slice.json",
    HERE.parent / "p_slice_restart" / "sony-p-slice-restart.json",
    HERE.parent / "p_inter_luma4_slice" / "sony-p-complete-third-slice.json",
    *(HERE / f"sony-p-vcl-{index}-complete.json" for index in range(3, 8)),
)
WORKERS = ("avc_cabac_inter_luma4.sv", "avc_uhd_inter_luma4_reconstruct.sv", "avc_uhd_p_raster_luma_flags.sv")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def result_for_slice(index, source, proof, run):
    first, last = source["first_mb"], source["last_mb"]
    samples = 384 * source["macroblocks"]
    if index == 0:
        require(proof["first_macroblock"] == first and proof["last_macroblock"] == last and
                run["native_reconstruction_samples_matched"] == samples, "first-slice reconstruction coverage differs")
        terminal = run["positive_terminate_arithmetic_and_bin"]
        require(terminal == proof["last_macroblock_stock_cabac"]["terminate"], "first-slice stock terminator differs")
        payload_bytes = run["cabac_payload_bytes_accepted"]
        inter = run["total_p_metrics"]
        reads, cycles, intra = inter["reference_fetches"], inter["model_cycles"], run["total_embedded_intra_model_cycles"]
    elif index == 1:
        window = proof["native_windows"][1]
        require((window["first_mb"], window["last_mb"]) == (first, last) and
                run["absolute_macroblocks_verified"] > last and
                run["native_reconstruction_samples_matched"] == run["absolute_macroblocks_verified"] * 384,
                "second-slice continuous reconstruction coverage differs")
        end = next(entry for entry in run["positive_terminate_observations"] if entry[0] == last)
        terminal, payload_bytes = end[1:5], end[5]
        require(terminal == window["stock_terminate"], "second-slice stock terminator differs")
        inter = run["inter_metrics_by_slice"][1]
        reads, cycles = inter["reference_fetches"], inter["model_cycles"]
        intra = sum(values["model_cycles"] for address, values in run["embedded_intra_observations"].items()
                    if first <= int(address) <= last)
    elif index == 2:
        require(proof["native_vcl"] == source and run["native_macroblocks_verified"] == source["macroblocks"] and
                run["reconstructed_samples_matched"] == samples, "third-slice reconstruction coverage differs")
        terminal, payload_bytes = run["positive_terminate_arithmetic_and_bin"], run["full_payload_bytes_accepted"]
        require(terminal == proof["stock_final_cabac"]["terminate"], "third-slice stock terminator differs")
        require(run["coded_inter_luma4_macroblocks_verified"] == len(source["outside_current_geometry"]),
                "third-slice luma 4x4 coverage differs")
        reads, cycles, intra = run["reference_reads"], run["model_cycles"], 0
    else:
        require(proof["native_vcl"] == source and run["native_macroblocks_verified"] == source["macroblocks"] and
                run["reconstructed_yuv_samples_matched"] == samples, f"VCL {index} reconstruction coverage differs")
        terminal, payload_bytes = run["positive_terminate"][:4], run["positive_terminate"][4]
        require(terminal == proof["observations"][0]["positive_terminate"][:4],
                f"VCL {index} terminator differs across schedules")
        require({int(address) for address in run["intra_reconstruction"]} ==
                {case["address"] for case in source["intra_macroblocks"]}, f"VCL {index} intra coverage differs")
        inter = run["reference_and_cycle_metrics"]
        reads, cycles = inter["reference_reads"], inter["inter_model_cycles"]
        intra = sum(case["model_cycles"] for case in run["intra_reconstruction"].values())
    require(terminal[3] == 1 and payload_bytes == source["cabac_payload_bytes"], f"VCL {index} native drain differs")
    return {
        "slice_index": index,
        "native_macroblocks": source["macroblocks"],
        "reconstructed_samples_matched": samples,
        "positive_terminate_bits_range_offset_bin": terminal,
        "cabac_payload_bytes_accepted": payload_bytes,
        "reference_reads": reads,
        "inter_model_cycles": cycles,
        "embedded_intra_model_cycles": intra,
    }


def summarize():
    inventory = json.loads(INVENTORY.read_text())
    require(all(path.is_file() for path in PROOFS),
            "canonical proof pending: " + ", ".join(path.name for path in PROOFS if not path.is_file()))
    proofs = [json.loads(path.read_text()) for path in PROOFS]
    require(len(inventory["slices"]) == len(proofs) == 8, "expected the original eight native VCLs")
    require(proofs[1]["sealed_first_slice_receipt_sha256"] == digest(PROOFS[0]) and
            proofs[2]["sealed_restart_sha256"] == digest(PROOFS[1]), "original early-slice proof seals differ")
    require(proofs[0]["cabac_payload_sha256"] == inventory["slices"][0]["cabac_payload_sha256"] and
            proofs[1]["native_windows"][1]["verified_cabac_payload_sha256"] == inventory["slices"][1]["cabac_payload_sha256"],
            "early-slice payload identity differs")
    require(proofs[1]["picture_inventory_sha256"] == digest(INVENTORY) and
            proofs[2]["sealed_picture_inventory_sha256"] == digest(INVENTORY), "early source inventory seal differs")
    position = 0
    macroblock_types = Counter()
    coded_inter_luma4 = 0
    for index, (proof, source) in enumerate(zip(proofs, inventory["slices"], strict=True)):
        require(proof["result"] == "PASS" and proof["verified_access_unit"] == 3 and
                source["first_mb"] == position and source["slice_index"] == index, "source VCL order or result differs")
        for key in ("ffmpeg_archive_sha256", "native_prefix_sha256"):
            require(proof["stock_oracle"][key] == inventory["stock_oracle"][key], f"VCL {index} source oracle differs")
        if index >= 3:
            require(proof["source_inventory_sha256"] == digest(INVENTORY), f"VCL {index} source inventory differs")
        require([row["configured_gap_cycles"] for row in proof["observations"]] == [0, 3],
                f"VCL {index} stall schedules differ")
        macroblock_types.update(source["macroblock_types"])
        coded_inter_luma4 += len(source["outside_current_geometry"])
        position = source["last_mb"]+1
    require(position == sum(macroblock_types.values()) == 32400, "absolute macroblock coverage differs")
    for filename in WORKERS:
        require(len({proof["compiled_sources_sha256"][filename] for proof in proofs[2:]})==1,
                f"later VCLs did not share {filename}")
    observations = []
    for schedule, gap in enumerate((0, 3)):
        slices = [
            result_for_slice(index, source, proof, proof["observations"][schedule])
            for index, (source, proof) in enumerate(zip(inventory["slices"], proofs, strict=True))
        ]
        totals = {key: sum(row[key] for row in slices) for key in
                  ("native_macroblocks", "reconstructed_samples_matched", "cabac_payload_bytes_accepted", "reference_reads",
                   "inter_model_cycles", "embedded_intra_model_cycles")}
        require(totals["native_macroblocks"] == 32400 and totals["reconstructed_samples_matched"] == 12441600,
                "whole-picture coverage differs")
        observations.append({"configured_gap_cycles": gap, **totals, "slices": slices})
    return {
        "schema": "hawkeye-sony-original-au3-complete-p-picture-v1",
        "result": "PASS",
        "verified_access_unit": 3,
        "width": 3840,
        "height": 2160,
        "first_macroblock": 0,
        "last_macroblock": 32399,
        "source_macroblock_types": dict(sorted(macroblock_types.items())),
        "source_coded_inter_luma4_macroblocks": coded_inter_luma4,
        "coverage_method": ("Complete native VCL replays. The restart proof also runs the first two VCLs "
                            "and the third VCL prefix on the same RTL instance."),
        "source_inventory_sha256": digest(INVENTORY),
        "source_native_prefix_sha256": inventory["stock_oracle"]["native_prefix_sha256"],
        "component_receipts_sha256": {str(path.relative_to(HERE.parent)): digest(path) for path in PROOFS},
        "observations": observations,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = json.dumps(summarize(), indent=2) + "\n"
    except ValueError as error:
        parser.error(str(error))
    if args.output:
        args.output.write_text(result)
        print(args.output)
    else:
        print(result, end="")
