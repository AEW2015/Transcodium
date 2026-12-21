#!/usr/bin/env python3
"""Replay and stage the proven short-prefix ProRes RUN classifier on exact C8."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from test_c2h_burst_width import C8


RUN = run_path(str(HERE.parent / "p1-readback/stage_run_prefix.py"))
SOURCE = RUN["SOURCE"]
QSF = f"{PROJECT}.qsf"
SCOPE = "C8 P4 ProRes RUN book with exhaustive codeword and streamed cycle-equivalence checks"


def checked_proof(observed):
    reference = json.loads(RUN["RECEIPT"].read_text())
    if any(observed[name] != reference[name] for name in (
        "source_sha256", "candidate_sha256", "normal_codewords", "wide_codewords",
        "testbench_sha256", "vectors_sha256", "observed",
    )):
        raise ValueError("the C8 decoder and RUN comparison differ from the proven source and coverage")


def compare(control, output, verilator):
    _, sources = checked_deck(control, C8)
    observed = RUN["compare_source"](sources[SOURCE], output, verilator)
    checked_proof(observed)
    proof = {"scope": SCOPE, "base_id": C8, "physical_hardware": False, **observed}
    receipt = output / "result.json"
    receipt.write_text(json.dumps(proof, indent=2) + "\n")
    print(receipt)


def checked_run_changes(fit, proof):
    checked_proof(proof)
    updated, normal, wide = RUN["candidate"](fit[SOURCE])
    if (proof["base_id"] != C8 or proof["scope"] != SCOPE or proof["physical_hardware"] is not False or
            (proof["candidate_sha256"], proof["normal_codewords"], proof["wide_codewords"]) !=
            (digest(updated), normal, wide)):
        raise ValueError("the C8 RUN classification proof does not bind this candidate")
    return {SOURCE: updated}, {"p4_run_prefix_source_sha256": digest(updated)}


def stage(control, receipt, output):
    proof = json.loads(receipt.read_text())
    decks = {name: checked_deck(control / name, C8) for name in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fit) or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("C8 fit and model RTL differ")
    updated, identity_fields = checked_run_changes(fit, proof)
    identity = {**fit_plan["base_id_preimage"], "parent": C8, **identity_fields}
    print(write_decks(output, decks, updated, identity))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    test = actions.add_parser("compare")
    candidate = actions.add_parser("stage")
    for command, names in ((test, ("control", "output")), (candidate, ("control", "receipt", "output"))):
        for name in names:
            command.add_argument(name, type=lambda value: Path(value).resolve())
    test.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control, args.output, args.verilator)
    else:
        stage(args.control, args.receipt, args.output)
