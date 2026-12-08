#!/usr/bin/env python3
"""Verify that the native B VCL receipts cover every macroblock in Sony AU1."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
FIRST = HERE.parent / "b_slice/sony-b-slice.json"
DISPATCH = HERE.parent / "b_dispatch/sony-b-dispatch.json"
PICTURE = HERE.parent / "b_dispatch/sony-b-picture-source.json"
THIRD = HERE.parent / "b_full_third_vcl/sony-b-full-third-vcl.json"
LATER = HERE.parent / "b_full_third_vcl/sony-b-later-vcls.json"
INDEX = HERE / "sony-b-later-source.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    data = path.read_bytes()
    return json.loads(data), sha256(data).hexdigest()


def context(proof):
    require(proof["native_au"] == 1 and proof["physical_hardware"] is False and proof["checkpoint_seeded"] is False and
            [obs["gap_cycles"] for obs in proof["observations"]] == [0, 3], "expected the two native RTL simulation schedules")


def verify(later_directory):
    picture, picture_hash = load(PICTURE)
    source, source_hash = load(INDEX)
    plan, plan_hash = load(LATER)
    first, first_hash = load(FIRST)
    dispatch, dispatch_hash = load(DISPATCH)
    third, third_hash = load(THIRD)
    require(picture["native_au"] == source["native_au"] == 1 and len(picture["slices"]) == 8 and
            picture["previous_rtl_sha256"] == dispatch["previous_first_vcl_sha256"] == first_hash and
            dispatch["source_audit_sha256"] == picture_hash and dispatch["global_reset_between_vcl"] is False and
            dispatch["native_vcl_starts_per_schedule"] == 2 and source["prior_third_rtl_sha256"] == third_hash and
            source["later_plan_sha256"] == plan_hash, "previous B receipts or source linkage differs")
    for proof in (first, dispatch, third):
        context(proof)

    only_first = picture["slices"][0]["macroblocks"]
    first_two = picture["slices"][1]["last_mb"] + 1
    require(first["macroblocks"] == only_first and first["single_slice_start_per_schedule"] is True and all(
            item["macroblocks"] == only_first and continued["macroblocks"] == first_two and
            item["total"] == continued["first_vcl"] and item["verilator_log_sha256"] == continued["first_vcl_log_sha256"]
            for item, continued in zip(first["observations"], dispatch["observations"], strict=True)),
            "first VCL coverage differs after dispatching the second")
    descriptions = [(FIRST, first_hash, (0, only_first - 1), first["last_terminate"], first["original_cabac_window_bytes"],
                     first["original_cabac_window_sha256"], [obs["total"] for obs in first["observations"]], (0, 0)),
                    (DISPATCH, dispatch_hash, (only_first, first_two - 1), dispatch["second_vcl_last_terminate"],
                     dispatch["second_vcl_cabac_window_bytes"], dispatch["second_vcl_cabac_window_sha256"],
                     [obs["second_vcl"] for obs in dispatch["observations"]], (0, 0))]
    later_receipts = [(THIRD, third, third_hash)]
    for audit, expected in zip(source["slices"], plan["slices"], strict=True):
        ordinal = audit["slice_number"]
        path = later_directory / f"sony-b-vcl-{ordinal}.json"
        proof, digest = load(path)
        context(proof)
        require(proof["slice_number"] == ordinal == expected["slice_number"] == len(later_receipts) + 3 and
                (proof["first_mb"], proof["last_mb"]) == (audit["first_mb"], audit["last_mb"]) ==
                (expected["first_mb"], expected["last_mb"]) and
                proof["later_source_index_sha256"] == source_hash and proof["sealed_third_rtl_sha256"] == third_hash and
                proof["source_inventory_sha256"] == audit["source_inventory_sha256"] and
                proof["native_terminate"] == audit["native_terminate"] == expected["native_terminate"] and
                proof["cabac_payload_bytes"] == expected["cabac_payload_bytes"] and
                proof["cabac_payload_sha256"] == expected["cabac_rbsp_payload_sha256"] and
                audit["stock_ffmpeg_compared_macroblocks"] == expected["macroblocks"] and
                len(audit["inter4_addresses"]) == expected["inter4_macroblocks"] and
                [item["address"] for item in proof["observations"][0]["inter4_macroblocks"]] == audit["inter4_addresses"],
                f"source identity or transform4 census differs for B VCL {ordinal}")
        start = proof["first_mb"]
        require(all(obs["native_start"] == [start, 0, start // 240, 0, 0, 9, 510, expected["initial_cabac_offset"]]
                    for obs in proof["observations"]), f"native arithmetic and edge start differs for B VCL {ordinal}")
        later_receipts.append((path, proof, digest))

    for path, proof, digest in later_receipts:
        start, last = proof["first_mb"], proof["last_mb"]
        count = last - start + 1
        terminate, size, payload = proof["native_terminate"], proof["cabac_payload_bytes"], proof["cabac_payload_sha256"]
        header = proof["native_vcl_header"]
        original = picture["slices"][header["slice_index"]]
        require(all(original[name] == value for name, value in header.items()) and
                (header["first_mb"], header["last_mb"], header["cabac_rbsp_payload_sha256"]) == (start, last, payload) and
                proof["single_slice_start_per_schedule"] is True and all(
                obs["macroblocks"] == count and obs["total_reconstruction_samples"] == count * 384 and
                obs["native_terminate_and_bytes"] == [last, *terminate, size] and
                re.fullmatch(r"[0-9a-f]{64}", obs["verilator_log_sha256"]) for obs in proof["observations"]),
                f"incomplete coverage or drain evidence in {path.name}")
        luma4, repeated = [obs["inter4_macroblocks"] for obs in proof["observations"]]
        require(luma4 == repeated and all(start <= a["address"] <= last and a["residual_slots"] == 26 and
                                         0 <= a["left_cbf"] < 16 and 0 <= a["top_cbf"] < 16 for a in luma4),
                f"transform4 residual or edge evidence differs in {path.name}")
        descriptions.append((path, digest, (start, last), terminate, size, payload,
                             [obs["inter"] for obs in proof["observations"]], (len(luma4), sum(a["residual_slots"] for a in luma4))))

    end = -1
    slices = []
    totals = [Counter(), Counter()]
    for original, description in zip(picture["slices"], descriptions, strict=True):
        path, digest, (start, last), terminate, size, payload, observations, (luma4, slots) = description
        require((start, last) == (original["first_mb"], original["last_mb"]) and start == end + 1 and start % 240 == 0 and
                original["macroblocks"] == last - start + 1 and terminate == original["native_terminate"] and terminate[-1] == 1 and
                size == original["rbsp_bytes"] - original["cabac_rbsp_byte_offset"] == (terminate[0] + 7) // 8 and
                payload == original["cabac_rbsp_payload_sha256"] and
                luma4 == original["unsupported_counts"].get("coded 4x4 luma residual", 0),
                f"original span, CABAC terminator, transform4 census or payload differs in {path.name}")
        pixels = original["macroblocks"] * 384
        intra = original["intra"]
        for total, obs in zip(totals, observations, strict=True):
            require(obs["prediction_samples"] == obs["reconstruction_samples"] == pixels - intra * 384,
                    f"original B pixel coverage differs in {path.name}")
            total.update({**obs, "reconstruction_samples": pixels, "intra_macroblocks": intra,
                          "inter4_macroblocks": luma4, "inter4_residual_slots": slots})
        slices.append({"slice_number": original["slice_index"] + 1, "first_mb": start, "last_mb": last,
                       "macroblocks": original["macroblocks"], "cabac_bytes": size, "cabac_sha256": payload,
                       "native_terminate": terminate, "intra_macroblocks": intra, "inter4_macroblocks": luma4,
                       "proof_name": path.name, "proof_sha256": digest})
        end = last
    require(end + 1 == picture["original_macroblocks"] == 32400 and totals[0] == totals[1],
            "B AU1 coverage has a gap or different cumulative results under stalls")
    return {"native_au": 1, "physical_hardware": False, "checkpoint_seeded": False,
            "native_prefix_sha256": picture["native_prefix_sha256"], "packet_manifest_sha256": picture["packet_manifest_sha256"],
            "picture_source_sha256": picture_hash, "later_source_index_sha256": source_hash,
            "macroblocks": end + 1, "continuous_full_vcl_prefix": [1, 2], "standalone_complete_vcls": [3, 4, 5, 6, 7, 8],
            "slices": slices, "observations": [{"gap_cycles": gap, **total} for gap, total in zip((0, 3), totals, strict=True)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--later-directory", type=Path, default=HERE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(args.later_directory), indent=2) + "\n"
    if args.output:
        args.output.write_text(report)
    else:
        print(report, end="")


if __name__ == "__main__":
    main()
