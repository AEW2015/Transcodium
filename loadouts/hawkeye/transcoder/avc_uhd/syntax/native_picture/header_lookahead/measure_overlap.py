#!/usr/bin/env python3
"""Calculate fixed-residual bounds and optional per-header overlap opportunities."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
QUEUE = HERE.parent / "chroma_elastic/sony-au0-chroma-elastic-vcl4.json"
QUEUE_SHA = "f265f5a50ebda627ed16f8c49d6f426c4cca2cff5b816e31aab0fb62bacee5c8"
SOURCE = HERE.parent / "context_handoff/sony-au0-context-handoff.json"
SOURCE_SHA = "e78266a556d5ef0431978909268f83b8a31cddc12df65ab8aee361353858ad3a"
CLOCK, CADENCE = 125_000_000, 32


def pinned(path, expected):
    body = path.read_bytes()
    if sha256(body).hexdigest() != expected:
        raise ValueError(f"sealed input differs for {path}")
    return json.loads(body)


def budget(queue, source):
    cycles = queue["slice_cycles"]
    outside = queue["bridge_cycle_partition"]["outside_residual"]
    residual = cycles - outside
    macroblocks = queue["matching_macroblocks"]
    observation = next(item for item in source["observations"] if item["gap_cycles"] == queue["gap_cycles"])
    vcl = next(item for item in observation["profile_by_vcl"] if item["first_mb"] == 12000)
    decision = queue["decision_commands"] - vcl["residual_arithmetic_commands"]["decision"]
    type_terminate = queue["terminate_commands"] - macroblocks
    if vcl["arithmetic_commands"]["decision"] != queue["decision_commands"] or type_terminate != 3183:
        raise ValueError("original VCL4 header arithmetic inventory changed")
    slot = CLOCK // CADENCE
    outside_commands = decision + queue["terminate_commands"]
    outside_minimum = outside_commands + macroblocks
    earlier = vcl["entropy_phase_cycles"]
    return {
        "observed_cycles": cycles, "observed_outside_residual_cycles": outside,
        "fixed_residual_cycles": residual, "modeled_slot": slot, "observed_gap": cycles - slot,
        "absolute_gap_if_all_outside_residual_cycles_removed_with_other_work_fixed": residual - slot,
        "source_header_decisions": decision, "source_type_terminate_commands": type_terminate,
        "source_macroblock_terminate_commands": macroblocks, "source_outside_residual_commands": outside_commands,
        "minimum_outside_edges_if_one_bin_accept_and_one_separate_header_per_macroblock": outside_minimum,
        "optimistic_removable_outside_edges_with_same_single_bin_issue": outside - outside_minimum,
        "optimistic_fixed_residual_cycles_with_same_single_bin_issue": residual + outside_minimum,
        "optimistic_fixed_residual_gap_with_same_single_bin_issue": residual + outside_minimum - slot,
        "earlier_control_type_pred_qp_cycles": sum(earlier[phase] for phase in ("type", "pred", "qp")),
        "inter_macroblock_handoffs": macroblocks - 1,
    }


def opportunity(path, limit):
    """Bound local parser/reconstruction overlap while the timestamped services stay fixed."""
    occupied = 0
    maximal = 0
    pairs = 0
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            address, prior_commit, syntax_available, pixel_credit, old_parse_begin, old_header_formed, old_header_take = (
                int(row[key]) for key in ("next_mb", "prior_terminate_commit", "syntax_available", "pixel_credit",
                                         "old_parse_begin", "old_header_formed", "old_header_take"))
            earliest = max(prior_commit + 1, syntax_available)
            if address != 12001 + pairs or not earliest <= old_parse_begin <= old_header_formed <= old_header_take or pixel_credit > old_header_take:
                raise ValueError(f"unordered baseline stage timestamps at next MB {address}")
            if min(prior_commit, syntax_available, pixel_credit) < 0:
                raise ValueError(f"unavailable stage timestamp at next MB {address}")
            parse_service = old_header_formed - old_parse_begin
            overlap = min(parse_service, max(0, pixel_credit - earliest))
            occupied += overlap
            maximal = max(maximal, overlap)
            pairs += 1
    if pairs != limit:
        raise ValueError(f"stage trace has {pairs} transitions but expected {limit}")
    return {"pairs": pairs, "maximum_local_overlap_cycles": maximal,
            "sum_of_local_overlap_opportunities_at_recorded_service_times": occupied}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--handoffs", type=Path, help="optional full VCL4 per-handoff timestamp CSV")
    args = parser.parse_args()
    result = budget(pinned(QUEUE, QUEUE_SHA), pinned(SOURCE, SOURCE_SHA))
    if args.handoffs is not None:
        result["local_opportunities"] = opportunity(args.handoffs, result["inter_macroblock_handoffs"])
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
