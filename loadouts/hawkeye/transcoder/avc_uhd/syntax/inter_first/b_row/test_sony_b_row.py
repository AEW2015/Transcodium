#!/usr/bin/env python3
"""Inventory the first Sony B row and replay its supported contiguous prefix."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_split"))
import test_sony_b_split as split


BASE = split.BASE
SPLIT_PROOF = HERE.parent / "b_split/sony-b-split.json"
PREFIX_INVENTORY = HERE.parent / "b_next/sony-b-next-inventory.json"
SHAPES = ("16x16", "16x8", "8x16", "8x8")


def shape(row):
    return next((name for name in SHAPES if row[f"partition_{name}"]), "intra" if row["intra"] else "other")


def features(row):
    references = sorted({(g["list"], g["ref_idx"], g["ffmpeg_ref_poc"]) for g in row["motion_grid"]})
    return {"mb_x": row["mb_x"], "partition": shape(row), "references": references,
            "direct": bool(row["direct"]), "skipped": bool(row["skipped"]), "intra": bool(row["intra"]),
            "weighted_bipred_idc": row["weighted_bipred_idc"], "transform_8x8": bool(row["transform_8x8"]),
            "cbp": row["cbp"], "qp": row["qp"], "terminate": row["cabac"]["terminate"]}


def limitations(info):
    reasons = []
    if info["skipped"]:
        reasons.append("B-skip has its own syntax exit")
    if info["intra"]:
        reasons.append("intra prediction")
    if info["partition"] not in ("16x16", "16x8"):
        reasons.append("partition shape")
    if info["references"] != [(1, 0, 65536)]:
        reasons.append("reference list or index")
    if info["weighted_bipred_idc"]:
        reasons.append("weighted biprediction")
    if not info["transform_8x8"]:
        reasons.append("residual path without 8x8 transform")
    return reasons


def inventory(rows):
    details = [features(row) for row in rows]
    boundary, unsupported, earliest_distinct = len(rows), [], None
    for info in details:
        reasons = limitations(info)
        if reasons:
            boundary = min(boundary, info["mb_x"])
            unsupported.append({**info, "reasons": reasons})
        if info["mb_x"] >= 11 and earliest_distinct is None and (
                info["partition"] not in ("16x16", "16x8") or info["references"] != [(1, 0, 65536)] or
                info["weighted_bipred_idc"]):
            earliest_distinct = info
    counts = Counter((row["partition"], "+".join(str(x) for x in sorted({ref[0] for ref in row["references"]})),
                      row["direct"], row["skipped"]) for row in details)
    return {"macroblocks": len(rows), "supported_prefix_count": boundary,
            "first_outside_replay": unsupported[0] if unsupported else None,
            "first_new_list_weight_or_partition_after_mb10": earliest_distinct,
            "profile_counts": [{"partition": partition, "lists": lists, "direct": direct, "skipped": skipped, "count": count}
                               for (partition, lists, direct, skipped), count in sorted(counts.items())]}


def replay(args, oracle, manifest, nine, previous, blocks):
    rows = oracle["macroblocks"][:blocks]
    stock = split.prior.decode_stock(args.ffmpeg, args.prefix, manifest, blocks)
    vectors, cabac, expected = split.vectors(args.work, args.fixture, manifest, args.headers,
                                            args.oracle_work / "b-next-probe.log", rows, stock, nine)
    BASE.require(sha256(cabac[:previous["cabac_window_bytes"]]).hexdigest() == previous["cabac_window_sha256"] and
                 json.dumps(expected[:11], sort_keys=True) == json.dumps(previous["source_macroblocks"], sort_keys=True),
                 "the source run changed the verified split and Direct prefix")
    executable, compiled = split.build(args.work, args.prior_work, Path(shutil.which(args.verilator) or args.verilator).resolve(),
                                       nine, blocks - 1)
    evidence = []
    for gap in (0, 3):
        run = subprocess.run([executable, args.reference, vectors, str(gap)], text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180)
        (args.work / f"gaps-{gap}.log").write_text(run.stdout)
        run.check_returncode()
        samples, fetches, decoded = 0, 0, 0
        for line in run.stdout.splitlines():
            au, x, pixels, mvd_commits, fetch_count, _, _, *stalls = map(int, line.split())
            BASE.require(au == split.AU and x == decoded and pixels == 384 and
                         mvd_commits == expected[x]["mvd_context_commits"] and
                         (all(stalls) if gap else not any(stalls)), f"B row stopped matching at MB {x}")
            samples += pixels
            fetches += fetch_count
            decoded += 1
        BASE.require(decoded == blocks, "the live B row stopped before the verified endpoint")
        evidence.append({"gap_cycles": gap, "macroblocks": decoded, "prediction_samples": samples,
                         "reconstruction_samples": samples, "reference_fetches": fetches})
    result = {"scope": "contiguous supported prefix of the original Sony B AU1 first row", "native_au": split.AU,
              "physical_hardware": False, "single_slice_start_per_schedule": True, "checkpoint_seeded": False,
              "earlier_split_receipt_sha256": BASE.digest(SPLIT_PROOF),
              "cabac_window_bytes": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
              "replayed_macroblocks": blocks, "last_terminate": expected[-1]["cabac"]["terminate"],
              "compiled_sources_sha256": compiled, "observations": evidence}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "prior_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--blocks", type=int)
    parser.add_argument("--inventory-only", action="store_true")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source = args.oracle_work / "sony-b-next-inventory.json"
    oracle = json.loads(source.read_text())
    reference_inventory = json.loads(PREFIX_INVENTORY.read_text())
    rows = oracle["macroblocks"]
    BASE.require(len(rows) == 240 and [r["mb_x"] for r in rows] == list(range(240)) and
                 rows[:12] == reference_inventory["macroblocks"] and reference_inventory["native_au"] == oracle["native_au"],
                 "expected the complete original B row preserving the archived prefix")
    manifest_path = args.fixture / "packet_manifest.json"
    original = json.loads(split.DIRECT.toprow.SEALED.read_text())
    BASE.require(BASE.digest(args.prefix) == oracle["native_prefix_sha256"] == reference_inventory["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == oracle["packet_manifest_sha256"] == original["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original["native_reference_i420_sha256"], "the original source or reference changed")
    overview = inventory(rows)
    overview.update(native_au=split.AU, source_inventory_sha256=BASE.digest(source),
                    earlier_inventory_sha256=BASE.digest(PREFIX_INVENTORY),
                    native_prefix_sha256=oracle["native_prefix_sha256"],
                    instrumented_sources_sha256=oracle["augmented_source_sha256"])
    inventory_path = args.work / "sony-b-first-row-inventory.json"
    inventory_path.write_text(json.dumps(overview, indent=2) + "\n")
    print(inventory_path, flush=True)
    if not args.inventory_only:
        limit = overview["supported_prefix_count"]
        blocks = limit if args.blocks is None else args.blocks
        BASE.require(11 <= blocks <= limit, "requested span must preserve the split and end before new syntax")
        nine, previous = (json.loads(path.read_text()) for path in (split.PRIOR_PROOF, SPLIT_PROOF))
        result = replay(args, oracle, json.loads(manifest_path.read_text()), nine, previous, blocks)
        result["row_inventory_sha256"] = BASE.digest(inventory_path)
        output = args.work / "sony-b-first-row-replay.json"
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(output)


if __name__ == "__main__":
    main()
