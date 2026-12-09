#!/usr/bin/env python3
"""Retire private descriptors and release Bank A commands on local clocks."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c2h_descriptor_retire import BASE, DIRECTED as DESCRIPTOR_PROOF, TOP, checked_sources as descriptor_sources
from stage_c8_bank_a_native_release import DIRECTED as BANK_PROOF, checked_sources as bank_sources


QSF = f"{PROJECT}.qsf"
ROUTED = HERE / "c8-local-grants-rx-routed-fit.json"
REAUDIT = HERE / "c8-local-grants-rx-release-reaudit.json"
HIP_STATUS = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|currentspeed_r[1]"


def stage(control, output):
    decks = {kind: checked_deck(control / kind, BASE) for kind in ("fit-project", "model-project")}
    prep, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 model and fit sources differ")
    routed = json.loads(ROUTED.read_bytes())
    release = json.loads(REAUDIT.read_bytes())
    fit_sha = digest((control / "fit-project" / "preparation.json").read_bytes())
    hip = routed["additional_paths"]["hip"]
    direct = hip["clock_pair_negative_rows"]
    if (routed["base_id"] != BASE or release["base_id"] != BASE or not routed["compile_pass"] or
            routed["fit_preparation_sha256"] != fit_sha or release["fit_preparation_sha256"] != fit_sha or
            not release["named_release_audit_pass"] or not hip["related_clock_census_complete"] or
            len(direct) != 1 or direct[0]["target"] != HIP_STATUS or direct[0]["check"] != "setup"):
        raise ValueError("expected exact routed 4dd timing and the shared release reaudit")

    bank = bank_sources(fit)
    descriptor = descriptor_sources(fit[TOP])
    if bank.keys() & descriptor.keys():
        raise ValueError("the two directed P4 source changes overlap")
    changes = {**bank, **descriptor}
    placement = (f"set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON "
                 f"-to {{{HIP_STATUS}}} -entity {PROJECT}\n")
    if placement.encode() in fit[QSF]:
        raise ValueError("a periphery setting already exists for the measured status path")
    fit[QSF] += ("\n# Periphery placement for the residual HIP status capture.\n" + placement).encode()

    identity = {**prep["base_id_preimage"], "parent": BASE, "quartus_qsf_sha256": digest(fit[QSF]),
                "p4_hip_status_placement_targets": [HIP_STATUS],
                "p4_retire_release_sources_sha256": {name: digest(data) for name, data in changes.items()},
                "p4_retire_release_receipts_sha256": {path.name: digest(path.read_bytes()) for path in
                                                      (BANK_PROOF, DESCRIPTOR_PROOF, ROUTED, REAUDIT)}}
    base = write_decks(output, decks, changes, identity)
    for kind in decks:
        checked_deck(output / kind, base)
    result = {"scope": "P4 paired C2H descriptor retirement and Bank A private release staging", "base_id": base,
              "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {kind: digest((output / kind / "preparation.json").read_bytes()) for kind in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
