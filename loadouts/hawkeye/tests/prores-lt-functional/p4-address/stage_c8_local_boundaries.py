#!/usr/bin/env python3
"""Combine exact P4 BAR completion snapshots and registered HMC command launch."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_bar_completion_sources import BENCH, sources as completion_sources
from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c8_hmc_registered_launch import BASE, DIRECTED as LAUNCH_PROOF, EMIF, checked_sources as launch_sources


COMPLETION_PROOF = HERE / "c8-bar-completion-split-directed.json"
QSF = f"{PROJECT}.qsf"


def stage(control, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 control model and fit sources differ")

    completion = completion_sources(control / "fit-project")
    launch = launch_sources(fit[EMIF])
    receipt_bytes = COMPLETION_PROOF.read_bytes()
    receipt = json.loads(receipt_bytes)
    completion_hashes = {name: digest(data) for name, data in completion.items()}
    if (completion != completion_sources(control / "model-project") or completion.keys() & launch.keys() or
            receipt["parent_base_id"] != BASE or receipt["physical_hardware"] or receipt["routed_timing_verified"] or
            receipt["candidate_sha256"] != completion_hashes or receipt["testbench_sha256"] != digest(BENCH.read_bytes()) or
            receipt["control_sha256"] != {name: digest(fit[name]) for name in completion}):
        raise ValueError("the split BAR completion sources differ from the directed proof")

    identity = {**preparation["base_id_preimage"], "parent": BASE,
                "p4_bar_completion_sources_sha256": completion_hashes,
                "p4_bar_completion_receipt_sha256": digest(receipt_bytes),
                "p4_registered_hmc_launch_sha256": digest(launch[EMIF]),
                "p4_registered_hmc_launch_receipt_sha256": digest(LAUNCH_PROOF.read_bytes())}
    base = write_decks(output, decks, {**completion, **launch}, identity)
    for name in decks:
        checked_deck(output / name, base)
    result = {"scope": "P4 BAR completion and Bank A HMC timing cuts, paired source staging", "base_id": base,
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {name: digest((output / name / "preparation.json").read_bytes()) for name in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
