#!/usr/bin/env python3
"""Measure warm I16 SIG/LAST pairs and second-bin bit credits on Sony AU0 VCL4."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from profile_vcl4_issue import MAP_ROLES, VECTORS_SHA, replay, row
from profile_vcl4_mps_pairs import MpsPairTrace


class CreditTrace(MpsPairTrace):
    def __init__(self, arithmetic):
        super().__init__(arithmetic)
        self.initialized = set()
        self.previous_warm = False
        self.bit_credits = Counter()

    def verify_pair_arithmetic(self, event):
        super().verify_pair_arithmetic(event)
        family, first_role = MAP_ROLES[self.previous_context]
        _, second_role = MAP_ROLES[self.context]
        if family in ("i16_dc", "i16_ac") and first_role == "sig" and second_role == "last":
            row.require(self.context == self.previous_context + 61 and self.previous_event[4] == 1,
                        "I16 SIG-to-LAST pair differs from the same-position context contract")
            warm = self.previous_warm and self.context in self.initialized
            required_bits = event[-1] - self.previous_event[-1]
            self.bit_credits[family, warm, required_bits] += 1

    def append(self, event):
        super().append(event)
        self.previous_warm = self.context in self.initialized
        if event[1] == self.decision:
            self.initialized.add(self.context)

    def result(self):
        return {**super().result(), "i16_sig_last_credits": self.bit_credits}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("ffmpeg_oracle_source", type=Path)
    args = parser.parse_args()
    issue = HERE.parent / "sony-au0-vcl4-issue-schedule.json"
    profile = HERE.parent / "sony-au0-vcl4-mps-pairs.json"
    row.require(row.digest(args.vectors) == VECTORS_SHA and row.digest(issue) == json.loads(profile.read_text())["issue_profile_sha256"],
                "Sony witness vector or issue profile identity differs")
    serial = replay(args.vectors, args.ffmpeg_oracle_source, trace_factory=CreditTrace)
    credits = serial.pop("i16_sig_last_credits")
    edges = serial.pop("mps_map_adjacent_edges")
    serial.pop("mps_map_disjoint_pairs")
    expected = sum(count for (family, first, second, _), count in edges.items()
                   if family in ("i16_dc", "i16_ac") and (first, second) == ("sig", "last"))
    row.require(json.loads(json.dumps(serial, sort_keys=True)) == json.loads(issue.read_text())["arithmetic_trace"] and
                sum(credits.values()) == expected == 112584, "the I16 credit census differs from the sealed source trace")
    result = {"scope": "Original Sony AU0 VCL4 I16 SIG/LAST pair context and bit-credit census", "physical_hardware": False,
              "vectors_sha256": VECTORS_SHA, "issue_profile_sha256": row.digest(issue),
              "source_pair_profile_sha256": row.digest(profile), "profile_script_sha256": row.digest(Path(__file__)),
              "macroblocks": serial["matched_macroblock_boundaries"], "eligible": expected,
              "both_contexts_warm": sum(count for (_, warm, _), count in credits.items() if warm),
              "both_contexts_warm_second_needs_zero_bits": sum(count for (_, warm, bits), count in credits.items() if warm and bits == 0),
              "census": [{"family": family, "both_contexts_warm": warm, "required_bits": bits, "count": count}
                         for (family, warm, bits), count in sorted(credits.items())]}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
