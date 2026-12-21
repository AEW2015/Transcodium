#!/usr/bin/env python3
"""Stage the exact q116 coefficient ring as a separate fit and replay variant."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from stage_p1_q116_coeff_timing import NARROW_IDCT, PARENT, RTL
from stage_p1_wide_av1 import DECKS, canonical, paired_sources, sha, verified_linux_inputs, write_profile


EVENTS = f"{RTL}/av1_coeff_events.sv"
ENTROPY = Path(__file__).resolve().parents[2] / "entropy"
DIAGONALS = "three-reverse-scan-diagonals"


def context_changes(project):
    comparison = ENTROPY / "context-diagonals-result.json"
    proof = json.loads(comparison.read_text())
    candidate = run_path(str(ENTROPY / "stage_av1_context_diagonals.py"))["stage"](project / EVENTS)
    if sha(candidate) != proof["candidate_event_rtl_sha256"]:
        raise ValueError("the diagonal context memory differs from the exact coefficient comparison")
    return {EVENTS: candidate}, sha(comparison.read_bytes())


def stage(control, output):
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    original = profile["source_identity"]
    if (parent != NARROW_IDCT or profile["base_id"] != parent or sha(canonical(original)) != parent or
            any(profile["preparation_sha256"][name] != sha((control / name / "preparation.json").read_bytes())
                for name in DECKS)):
        raise ValueError("expected the exact routed narrow q116 source pair")
    rtl, proof_sha = context_changes(control / "fit-project")
    if context_changes(control / "model-project") != (rtl, proof_sha):
        raise ValueError("the exact context variant differs across decks")
    host, firmware = verified_linux_inputs(control, original)
    identity = {**original, "parent": parent, "coefficient_oracle_parent": PARENT,
                "scope": "P1 q116 narrow IDCT with diagonal coefficient context storage",
                "coefficient_context_diagonals": DIAGONALS, "context_differential_sha256": proof_sha,
                "rtl_changes_sha256": {**original["rtl_changes_sha256"], EVENTS: sha(rtl[EVENTS])}}
    return write_profile(control, output, preparation, verify, identity, rtl, host, firmware)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    print(stage(args.control, args.output)["base_id"])
