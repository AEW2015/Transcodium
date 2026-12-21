#!/usr/bin/env python3
"""Combine the P4 C2H, reader, and Bank A PHY timing follow-ups."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c2h_descriptor_capture import P4_BASE, sources as descriptor_sources
from stage_p4_phy_reset_placement import phy_overlay
from stage_pcm_sample_select import checked_reader


QSF = f"{PROJECT}.qsf"
DESCRIPTOR_PROOF = HERE / "c8-successor-c2h-descriptor-model.json"
READER_PROOF = HERE / "c8-successor-sample-select-directed.json"


def stage(control, donor_fit, output):
    decks = {name: checked_deck(control / name, P4_BASE) for name in ("fit-project", "model-project")}
    preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 control model and fit sources differ")

    capture = descriptor_sources(control / "fit-project")
    descriptor = json.loads(DESCRIPTOR_PROOF.read_text())
    capture_sha = {name: digest(value) for name, value in capture.items()}
    if (descriptor["parent_base_id"] != P4_BASE or descriptor["candidate_sha256"] != capture_sha or
            descriptor["external_trace_cycles"] != 102 or descriptor["physical_hardware"] or
            descriptor["routed_timing_measured"] or descriptor_sources(control / "model-project") != capture):
        raise ValueError("the C2H descriptor replay does not bind these paired sources")
    reader, reader_fields = checked_reader(fit, READER_PROOF)
    if capture.keys() & reader.keys():
        raise ValueError("P4 follow-up timing sources overlap")
    qsf, phy = phy_overlay(control / "fit-project", donor_fit)
    fit[QSF] = qsf

    changes = {**capture, **reader}
    identity = {**preparation["base_id_preimage"], **reader_fields, "parent": P4_BASE,
                "p4_c2h_descriptor_capture_sha256": capture_sha,
                "p4_c2h_descriptor_receipt_sha256": digest(DESCRIPTOR_PROOF.read_bytes()),
                "p4_phy_reset_placement": phy, "quartus_qsf_sha256": phy["fit_qsf_sha256"]}
    base = write_decks(output, decks, changes, identity)
    for name in decks:
        checked_deck(output / name, base)
    report = {"scope": "P4 follow-up combining two cycle-checked cuts and measured PHY placement",
              "parent_base_id": P4_BASE, "base_id": base, "physical_hardware": False,
              "routed_timing_measured": False, "source_identity": identity,
              "preparation_sha256": {name: digest((output / name / "preparation.json").read_bytes()) for name in decks}}
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "donor_fit", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    stage(args.control, args.donor_fit, args.output)
