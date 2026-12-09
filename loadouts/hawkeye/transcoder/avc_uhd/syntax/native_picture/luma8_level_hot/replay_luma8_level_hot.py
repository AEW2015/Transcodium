#!/usr/bin/env python3
"""Replay original VCL4 with a local LUMA8 level mirror and no-offer attribution."""

from stage_luma8_level_hot import CHROMA, HERE, overlay
from replay_luma8_map_hot import run_context_mirror, sign


CONTROL = CHROMA / "sony-au0-chroma-level-hot-vcl4.json"
CONTROL_SHA = "9f52c00dba168590c48b152194ee507aa70f44f5482d4a2abecd39800c7052de"


OWNERS = ("i16_dc", "i16_ac", "i16_chroma", "i8_luma", "i8_chroma", "between_owners")
BLOCK_STATES = ("block_transfer", "reconstruction_blocked_only", "test_schedule_blocked_only", "both_blocked")
SUBSETS = ("coefficient_result", "level_start")


def no_offer_checks(output, buckets):
    path = output / "no-offer-attribution.log"
    owners = {}
    grand_total = 0
    for index, line in enumerate(path.read_text().splitlines()):
        number, *metrics = map(int, line.split())
        sign.require(index == number < len(OWNERS) and len(metrics) == 14, "malformed native no-offer attribution")
        block = dict(zip(BLOCK_STATES, metrics[:4], strict=True))
        subsets = dict(zip(SUBSETS, metrics[4:6], strict=True))
        states = metrics[6:]
        total = sum(block.values()) + sum(states)
        grand_total += total
        owners[OWNERS[index]] = {"no_offer_cycles": total, "block_handshakes": block, "cycles_without_block_valid_by_state": states,
                                 "subsets_within_the_state_counts": subsets}
    sign.require(len(owners) == len(OWNERS) and grand_total == buckets["worker_no_offer"],
                 "native owner/state attribution does not match the established worker no-offer counter")
    return {"worker_no_offer_attribution_by_owner": owners, "worker_no_offer_attribution_log_sha256": sign.digest(path)}


if __name__ == "__main__":
    run_context_mirror(__doc__, overlay, CONTROL, CONTROL_SHA, "luma8-level", ("luma8_levels",), 10, no_offer_checks)
