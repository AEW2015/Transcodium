#!/usr/bin/env python3
"""Count original Sony VCL4 map pairs that can skip first-bin renormalization."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from profile_vcl4_issue import HERE, MAP_ROLES, VECTORS_SHA, IssueTrace, replay, row


class MpsPairTrace(IssueTrace):
    def __init__(self, arithmetic):
        super().__init__(arithmetic)
        self.bit_position = 9
        self.previous_mps_without_renorm = False
        self.previous_available = False
        self.eligible_edges = Counter()
        self.pairs = Counter()
        self.range_table = arithmetic["RANGE_COLUMNS"]
        self.transitions = arithmetic["TRANSITIONS"]
        self.previous_event = None
        self.previous_input_interval = self.current_interval = 510

    def verify_pair_arithmetic(self, second):
        first = self.previous_event
        first_state = first[2]
        second_state, second_mps = second[2:4]
        interval = self.previous_input_interval
        first_lps = self.range_table[64 * (interval // 64 - 4) + first_state]
        intermediate = interval - first_lps
        offset = first[-2]
        # The four second LPS ranges depend only on the selected context.
        # Select the quadrant using the first updated range and subtract
        # the two LPS widths together to form the second comparison.
        second_lps = self.range_table[second_state::64][intermediate // 64 - 4]
        cutoff = interval - (first_lps + second_lps)
        second_is_mps = offset < cutoff
        result_range = cutoff if second_is_mps else second_lps
        result_offset = offset if second_is_mps else offset - cutoff
        normalization = 9 - result_range.bit_length()
        observed_range, observed_offset, observed_bits = second[-3:]
        same_context = self.previous_context == self.context
        row.require(256 <= intermediate <= 510 and intermediate == first[-3] and
                    (not same_context or first[6:8] == second[2:4]) and
                    second[4] == (second_mps if second_is_mps else 1 - second_mps) and
                    second[6] == self.transitions[2 * second_state + second_is_mps] and
                    second[7] == (second_mps if second_state != 0 or second_is_mps else 1 - second_mps) and
                    observed_range == result_range << normalization and
                    observed_offset >> normalization == result_offset and
                    observed_bits - first[-1] == normalization, "two-bin arithmetic differs from the serial oracle")

    def append(self, event):
        mode = event[1]
        mps, symbol = event[3:5]
        interval, _, bits = event[-3:]
        previous = MAP_ROLES.get(self.previous_context)
        current = MAP_ROLES.get(self.context) if mode == self.decision else None
        eligible = (self.previous_mps_without_renorm and previous is not None and current is not None
                    and previous[0] == current[0])
        if eligible:
            self.verify_pair_arithmetic(event)
            family, first_role = previous
            _, second_role = current
            context_relation = "same_context" if self.previous_context == self.context else "different_context"
            edge = (family, first_role, second_role, context_relation)
            self.eligible_edges[edge] += 1
            if self.previous_available:
                self.pairs[edge] += 1
        self.previous_available = current is not None and not (eligible and self.previous_available)
        self.previous_mps_without_renorm = mode == self.decision and symbol == mps and bits == self.bit_position
        if self.previous_mps_without_renorm:
            row.require(256 <= interval <= 510, "an unshifted MPS must leave a normalized arithmetic range")
        self.bit_position = bits
        self.previous_input_interval, self.current_interval = self.current_interval, interval
        self.previous_event = event
        super().append(event)

    def result(self):
        return {**super().result(), "mps_map_adjacent_edges": self.eligible_edges, "mps_map_disjoint_pairs": self.pairs}


def measure(vectors, reference_source):
    row.require(row.digest(vectors) == VECTORS_SHA, "expected the pinned original VCL4 vectors")
    baseline_path = HERE / "sony-au0-vcl4-issue-schedule.json"
    control = json.loads(baseline_path.read_bytes())["arithmetic_trace"]
    result = replay(vectors, reference_source, trace_factory=MpsPairTrace)
    adjacent = result.pop("mps_map_adjacent_edges")
    disjoint = result.pop("mps_map_disjoint_pairs")
    row.require(json.loads(json.dumps(result, sort_keys=True)) == control,
                "the trace differs from the original measured VCL4 arithmetic sequence")
    all_count = sum(disjoint.values())
    return {"scope": "Original Sony AU0 VCL4 arithmetic trace, first decision is MPS with zero renormalization",
            "physical_hardware": False, "vectors_sha256": VECTORS_SHA, "issue_profile_sha256": row.digest(baseline_path),
            "ending_position": result["ending_position"], "macroblocks": result["matched_macroblock_boundaries"],
            "adjacent_edges_and_pair_arithmetic_checks": sum(adjacent.values()), "disjoint_pairs": all_count,
            "disjoint_pairs_same_context": sum(value for key, value in disjoint.items() if key[-1] == "same_context"),
            "unrestricted_disjoint_same_map_pairs": sum(result["all_same_map_pairs_disjoint_if_both_successors_available"].values()),
            "by_map_successor": [{"map": family, "first": first, "second": second, "context": relation,
                                  "edges": edges, "disjoint_pairs": disjoint[(family, first, second, relation)]}
                                 for (family, first, second, relation), edges in sorted(adjacent.items())]}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("ffmpeg_oracle_source", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.vectors, args.ffmpeg_oracle_source), indent=2))
