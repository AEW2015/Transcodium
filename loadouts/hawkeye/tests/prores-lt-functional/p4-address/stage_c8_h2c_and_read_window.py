#!/usr/bin/env python3
"""Stage the P4 local H2C descriptor and Bank A private read-window cuts."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_h2c_bar_descriptor import PARENT, PROOF, SOURCE, checked_sources as descriptor_sources


sys.path.append(str(HERE.parent / "p1-readback"))
from stage_read_window_storage import DIRECTED, READ_WINDOW, checked_sources as read_window_sources


QSF = f"{PROJECT}.qsf"
ROUTED = HERE / "c8-retire-release-routed-fit.json"
READ_AUDIT = HERE / "audit_c8_read_window_storage.tcl"


def stage(control, output):
    decks = {kind: checked_deck(control / kind, PARENT) for kind in ("fit-project", "model-project")}
    prep, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 model and fit sources differ")
    routed = json.loads(ROUTED.read_bytes())
    if (routed["base_id"] != PARENT or not routed["compile_pass"] or
            routed["fit_preparation_sha256"] != digest((control / "fit-project" / "preparation.json").read_bytes())):
        raise ValueError("expected the exact routed 4e0730 control and receipt")

    changes = descriptor_sources(fit[SOURCE]) | read_window_sources(fit[READ_WINDOW])
    identity = {**prep["base_id_preimage"], "parent": PARENT,
                "p4_h2c_bar_descriptor_sha256": digest(changes[SOURCE]),
                "p4_read_window_storage_sha256": digest(changes[READ_WINDOW]),
                "p4_phy_reset_timing_profile": "local-native",
                "p4_read_window_audit_sha256": digest(READ_AUDIT.read_bytes()),
                "p4_h2c_and_read_window_receipts_sha256": {path.name: digest(path.read_bytes()) for path in
                                                           (PROOF, DIRECTED, ROUTED)}}
    base = write_decks(output, decks, changes, identity)
    for kind in decks:
        checked_deck(output / kind, base)
    result = {"scope": "P4 local H2C descriptor and Bank A private read-window staging", "base_id": base,
              "parent_base_id": PARENT, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {kind: digest((output / kind / "preparation.json").read_bytes()) for kind in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
