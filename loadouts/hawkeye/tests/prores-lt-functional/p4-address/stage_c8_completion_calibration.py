#!/usr/bin/env python3
"""Stage the P4 H2C completion and Bank A calibration boundaries on b5f7."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c8_bank_a_calibration_admission import PROOF as BANK_PROOF, checked_sources as bank_sources
from stage_c8_h2c_completion_reject import BASE, H2C, PROOF as H2C_PROOF, checked_sources as upload_sources


ROUTED = HERE / "c8-h2c-read-window-routed-fit.json"
AUDIT = HERE / "audit_c8_completion_calibration.tcl"
QSF = f"{PROJECT}.qsf"


def stage(control, output):
    decks = {kind: checked_deck(control / kind, BASE) for kind in ("fit-project", "model-project")}
    prep, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 model and fit sources differ")
    routed = json.loads(ROUTED.read_bytes())
    if (routed["base_id"] != BASE or not routed["compile_pass"] or
            routed["fit_preparation_sha256"] != digest((control / "fit-project" / "preparation.json").read_bytes())):
        raise ValueError("expected the exact routed b5f7 control and receipt")

    changes = upload_sources(fit[H2C]) | bank_sources(fit)
    identity = {**prep["base_id_preimage"], "parent": BASE,
                "p4_completion_calibration_sha256": {name: digest(data) for name, data in changes.items()},
                "p4_completion_calibration_audit_sha256": digest(AUDIT.read_bytes()),
                "p4_completion_calibration_input_receipts_sha256": {
                    path.name: digest(path.read_bytes()) for path in (H2C_PROOF, BANK_PROOF, ROUTED)}}
    base = write_decks(output, decks, changes, identity)
    for kind in decks:
        checked_deck(output / kind, base)
    result = {"scope": "P4 staged malformed H2C retirement and local Bank A calibration admission",
              "base_id": base, "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {kind: digest((output / kind / "preparation.json").read_bytes()) for kind in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
