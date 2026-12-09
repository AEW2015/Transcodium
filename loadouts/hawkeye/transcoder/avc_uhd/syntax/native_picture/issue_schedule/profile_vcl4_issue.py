#!/usr/bin/env python3
"""Profile native Sony AU0 VCL4 CABAC successors and reconcile issue cycles."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import test_sony_native_i_picture as native


row = native.row
VECTORS_SHA = "bd7ab22c0cbf9302a97d8ea7e82923d9785d53f64083b219850aa9e6abe544ae"
MONITOR_SHA = "2858b32a3f5fbc4f4ef746b32387fa639353504fa7c8a000ce6a823ecb6a982b"
RTL_RECEIPT = HERE.parent / "luma8_map_turnover/sony-au0-luma8-map-turnover-vcl4.json"
RTL_SHA = "33d11c01dfa13f6ebad27d7f87f71a94ed92e2030959529105dabe129d97cf8c"
AU_RECEIPT = HERE.parent / "context_handoff/sony-au0-context-handoff.json"
AU_SHA = "e78266a556d5ef0431978909268f83b8a31cddc12df65ab8aee361353858ad3a"


def map_roles():
    roles = {}
    for name, sig, sig_count, last, last_count in (
        ("i16_dc", 105, 15, 166, 15), ("i16_ac", 120, 14, 181, 14),
        ("chroma_dc", 149, 3, 210, 3), ("chroma_ac", 152, 14, 213, 14), ("luma8", 402, 15, 417, 9),
    ):
        for role, start, count in (("sig", sig, sig_count), ("last", last, last_count)):
            roles.update((context, (name, role)) for context in range(start, start + count))
    return roles


MAP_ROLES = map_roles()
LEVEL_FAMILIES = {
    context: name
    for name, start, end in (("i16", 227, 247), ("chroma", 257, 276), ("luma8", 426, 436))
    for context in range(start, end)
}


class IssueTrace:
    def __init__(self, arithmetic):
        self.decision, self.bypass, self.terminate = (arithmetic[name] for name in ("DECISION", "BYPASS", "TERMINATE"))
        self.commands = Counter()
        self.context = None
        self.previous_mode = None
        self.previous_context = None
        self.previous_symbol = None
        self.map_pair_open = False
        self.map_edges = Counter()
        self.disjoint_map_pairs = Counter()
        self.sign_to_level = Counter()
        self.run = []
        self.bypass_runs = Counter()
        self.escape_orders = Counter()

    def flush_bypass(self):
        if not self.run:
            return
        size = len(self.run)
        self.bypass_runs[size] += 1
        if size > 1:
            order = self.run.index(0)
            row.require(size == 2 * order + 2, "bypass escape does not match unary, suffix, sign shape")
            self.escape_orders[order] += 1
        self.run.clear()

    def append(self, event):
        kind, mode, _, _, symbol, *_ = event
        row.require(kind == "C", "unexpected non-command arithmetic event")
        self.commands[mode] += 1
        if mode == self.bypass:
            self.run.append(symbol)
        else:
            self.flush_bypass()
        previous = MAP_ROLES.get(self.previous_context)
        current = MAP_ROLES.get(self.context) if mode == self.decision else None
        same_map = previous is not None and current is not None and previous[0] == current[0]
        if same_map:
            family, earlier = previous
            _, later = current
            row.require((earlier, self.previous_symbol, later) in (("sig", 0, "sig"), ("sig", 1, "last"),
                                                                  ("last", 0, "sig")),
                        "same-map contexts do not match legal successor roles")
            self.map_edges[family, earlier, self.previous_symbol, later] += 1
            if self.map_pair_open:
                self.disjoint_map_pairs[family] += 1
        self.map_pair_open = current is not None and not (same_map and self.map_pair_open)
        if self.previous_mode == self.bypass and mode == self.decision and self.context in LEVEL_FAMILIES:
            self.sign_to_level[LEVEL_FAMILIES[self.context]] += 1
        self.previous_mode, self.previous_symbol = mode, symbol
        self.previous_context = self.context if mode == self.decision else None

    def result(self):
        self.flush_bypass()
        return {
            "decision_commands": self.commands[self.decision],
            "bypass_commands": self.commands[self.bypass],
            "terminate_commands": self.commands[self.terminate],
            "consecutive_bypass_length_counts": dict(sorted(self.bypass_runs.items())),
            "escape_prefix_orders": dict(sorted(self.escape_orders.items())),
            "all_adjacent_bypass_pairs_disjoint_upper_bound": sum(
                (length // 2) * count for length, count in self.bypass_runs.items()),
            "fixed_suffix_and_sign_pairs_disjoint": sum(
                ((order + 1) // 2) * count for order, count in self.escape_orders.items()),
            "fixed_suffix_and_sign_width4_savings": sum(
                (order + 1 - (order + 4) // 4) * count for order, count in self.escape_orders.items()),
            "adjacent_same_map_edges": {
                f"{name}:{earlier}={symbol}->{later}": count
                for (name, earlier, symbol, later), count in sorted(self.map_edges.items())
            },
            "sig_to_last_pairs_disjoint": sum(count for (_, earlier, _, later), count in self.map_edges.items()
                                                if earlier == "sig" and later == "last"),
            "all_same_map_pairs_disjoint_if_both_successors_available": dict(sorted(self.disjoint_map_pairs.items())),
            "sign_to_level_decision_edges": dict(sorted(self.sign_to_level.items())),
        }


class ProfileCabac(row.Cabac):
    def decision(self, index):
        self.trace.events.context = index
        return super().decision(index)


def replay(vectors, source, *, trace_factory=IssueTrace):
    arithmetic = runpy.run_path(str(row.REFERENCE))
    rom = [int(word, 16) for word in re.findall(r"17'h([0-9a-f]{5})", row.TABLE.read_text())]
    tables, table_hashes = row.source_tables(source)
    with vectors.open() as fixture:
        for _ in range(3):
            previous = next(fixture).split()
            for _ in range(int(previous[-1])):
                next(fixture)
        header = next(fixture).split()
        au, first_mb, qp, initial, prefix_bytes, cabac_start = map(int, header[:6])
        count = int(header[-1])
        rbsp = bytes.fromhex(header[-2])
        row.require((au, first_mb, count) == (0, 12000, 4080) and cabac_start <= prefix_bytes,
                    "expected original AU0 VCL4 geometry and CABAC start")
        decoder = ProfileCabac(rbsp[cabac_start:], qp, rom, arithmetic)
        row.require(decoder.initial == initial, "original VCL4 initial offset differs")
        commands = trace_factory(arithmetic)
        decoder.trace.events = commands
        above, previous_mb = [None] * native.MB_COLS, None
        for offset in range(count):
            expected = tuple(map(int, next(fixture).split(maxsplit=4)[:4]))
            local_y, x = divmod(offset, native.MB_COLS)
            left = previous_mb if x else None
            if local_y == 0:
                mb = row.syntax(decoder, left)
                _, mb["coded"] = row.residual(decoder, mb, left, tables)
            else:
                mb = native.live.source_second_row.syntax(decoder, previous_mb, left, above[x])
                _, mb["coded"] = native.live.source_second_row.residual(decoder, mb, left, above[x], tables)
            terminal = decoder.terminate()
            row.require((mb["tx8"], *decoder.position()) == expected and terminal == (offset + 1 == count),
                        f"native VCL4 CABAC boundary differs at MB {first_mb + offset}")
            above[x], previous_mb = mb, mb
    return {**commands.result(), "matched_macroblock_boundaries": count, "ending_position": decoder.position(),
            "starting_cabac_byte": cabac_start, "rbsp_sha256": sha256(rbsp).hexdigest(),
            "source_table_sha256": table_hashes, "context_rom_sha256": row.digest(row.TABLE),
            "arithmetic_oracle_sha256": row.digest(row.REFERENCE)}


def prove_pair():
    """Two bypasses preserve range and exactly partition a two-bit offset."""
    checked = 0
    for rng in range(256, 511):
        for offset in range(rng):
            for bits in range(4):
                first, middle = divmod(2 * offset + (bits >> 1), rng)
                second, end = divmod(2 * middle + (bits & 1), rng)
                pair = divmod(4 * offset + bits, rng)
                row.require(pair == (2 * first + second, end), "two-bin bypass mismatch")
                checked += 1
    return checked


def model_ideal_issue(loads, lanes, horizon):
    """Pack unit-time bins while never scheduling one slice on two lanes at once."""
    row.require(max(loads) <= horizon and sum(loads) <= lanes * horizon, "ideal issue budget cannot fit loads")
    lane, cursor = 0, 0
    allocations = {}
    for vcl, load in enumerate(loads, 1):
        first = min(load, horizon - cursor)
        segments = [(lane, cursor, cursor + first)] if first else []
        cursor += first
        if first < load:
            lane += 1
            cursor = load - first
            segments.append((lane, 0, cursor))
        segments.sort(key=lambda item: item[1])
        if len(segments) == 2:
            row.require(segments[0][2] <= segments[1][1], "slice ran concurrently across issue lanes")
        allocations[vcl] = segments
    row.require(lane < lanes, "ideal schedule used extra lanes")
    for unit in range(lanes):
        spans = sorted((start, finish) for segments in allocations.values()
                       for lane, start, finish in segments if lane == unit)
        row.require(all(earlier[1] <= later[0] for earlier, later in zip(spans, spans[1:])), "issue lane overlapped")
    for vcl, segments in allocations.items():
        row.require(sum(end - start for _, start, end in segments) == loads[vcl - 1], "source bin omitted")
    return {"arithmetic_only": True, "ideal_cycles": horizon, "lanes": lanes,
            "slice_lane_switches": sum(len(segments) - 1 for segments in allocations.values()),
            "per_vcl_zero_based_lane_and_cycle_intervals": allocations}


def account(rtl, monitor, au, trace):
    clock_hz, frames_hz = 125_000_000, 32
    slot = clock_hz // frames_hz
    measured = {
        "outside_residual": rtl["slice_cycles"] - monitor["cycles"],
        "residual_retire": monitor["response_consumed"],
        "worker_no_offer": monitor["worker_no_offer"],
        "no_same_edge_replacement": monitor["requests"],
        "registered_context_reads": monitor["lookup_cycles"],
        "cold_command_stage": monitor["command_issued"],
        "late_response_edges": monitor["response_not_ready"],
    }
    total = sum(measured.values())
    row.require(total == rtl["slice_cycles"] and monitor["direct_issued"] + monitor["request_only"] == monitor["requests"],
                "measured cycle counters do not balance")
    source_count = sum(trace[key] for key in ("decision_commands", "bypass_commands", "terminate_commands"))
    row.require(all(trace[key] == rtl[key] for key in ("decision_commands", "bypass_commands", "terminate_commands"))
                and trace["ending_position"][0] == rtl["cabac_bits_consumed"], "native command profile differs from RTL")
    removable = sum(measured[key] for key in ("no_same_edge_replacement", "registered_context_reads", "cold_command_stage"))
    stack = total - removable
    loads = [sum(slice_data["arithmetic_commands"].values()) for slice_data in au["observations"][1]["profile_by_vcl"]]
    row.require(loads[3] == source_count and len(loads) == 8, "whole-picture command profile differs")
    lane_minimum = (sum(loads) + slot - 1) // slot
    ideal_horizon = max(max(loads), (sum(loads) + lane_minimum - 1) // lane_minimum)
    pair_ceiling = sum(trace["all_same_map_pairs_disjoint_if_both_successors_available"].values())
    return {
        "clock_hz_assumed": clock_hz, "frames_per_second": frames_hz, "slot_cycles": slot,
        "slice_measured_cycles": total, "measured_disjoint_edge_partition": measured,
        "bypass_responses_without_replacement": rtl["bypass_responses_without_replacement"],
        "fixed_other_work_projection_after_all_context_and_turnover_edges_removed": stack,
        "shortfall_in_that_projection": stack - slot,
        "max_no_offer_edges_if_other_measured_categories_stay_fixed_after_removals": measured["worker_no_offer"] - (stack - slot),
        "one_edge_per_source_command_plus_init": source_count + 1,
        "ideal_one_edge_per_command_margin": slot - source_count - 1,
        "all_slice_source_command_counts": loads,
        "picture_source_commands": sum(loads),
        "one_bin_issue_lane_equivalents_for_the_picture_rounding_up": lane_minimum,
        "shortest_two_static_slice_owners_combined_commands": sum(sorted(loads)[:2]),
        "picture_i420_writer_payload_bytes_per_second": 3840 * 2160 * 3 // 2 * frames_hz,
        "arithmetic_only_preemptive_issue_model": model_ideal_issue(loads, lane_minimum, ideal_horizon),
        "shortfall_after_same_map_and_all_bypass_pairs_ideal": stack - slot - pair_ceiling
        - trace["all_adjacent_bypass_pairs_disjoint_upper_bound"],
        "shortfall_after_same_map_and_known_bypass_tail_pairs_ideal": stack - slot - pair_ceiling
        - trace["fixed_suffix_and_sign_pairs_disjoint"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("ffmpeg_oracle_source", type=Path)
    parser.add_argument("residual_issue_monitor", type=Path)
    args = parser.parse_args()
    pinned = {"vectors": args.vectors, "monitor": args.residual_issue_monitor,
              "vcl4_rtl_receipt": RTL_RECEIPT, "au0_rtl_receipt": AU_RECEIPT}
    expected = dict(zip(pinned, (VECTORS_SHA, MONITOR_SHA, RTL_SHA, AU_SHA), strict=True))
    row.require({name: row.digest(path) for name, path in pinned.items()} == expected, "pinned input checksum differs")
    rtl, au = (json.loads(path.read_text()) for path in (RTL_RECEIPT, AU_RECEIPT))
    monitor = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", args.residual_issue_monitor.read_text())}
    trace = replay(args.vectors, args.ffmpeg_oracle_source)
    checked = prove_pair()
    print(json.dumps({"schema": "hawkeye-sony-au0-vcl4-issue-profile-v1", "pinned_sha256": expected,
                      "arithmetic_trace": trace, "two_bypass_arithmetic_states_checked": checked,
                      "budget": account(rtl, monitor, au, trace)}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
