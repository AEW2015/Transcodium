#!/usr/bin/env python3
"""Combine the measured C8 performance and independent timing changes."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c8_hip_captures import hip_qsf
from stage_c8_run_order import checked_run_changes
from stage_native_command_capture import checked_command_changes
from test_c2h_burst_width import C8, checked_width_changes


QSF = f"{PROJECT}.qsf"
RECEIPTS = {
    "width": "c8-c2h-width-model.json",
    "joined": "c8-c2h-16-joined-replay.json",
    "command": "c8-native-command-capture-directed.json",
    "run": "c8-run-order-directed.json",
    "hip": "c8-hip-captures-staged.json",
}


def identity_digest(preimage):
    return digest(json.dumps(preimage, sort_keys=True, separators=(",", ":")).encode())


def stage(control, output):
    decks = {name: checked_deck(control / name, C8) for name in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fit) or any(fit[path] != model[path] for path in fit if path != QSF):
        raise ValueError("C8 fit and model RTL differ")
    receipts = {key: (HERE / name).read_bytes() for key, name in RECEIPTS.items()}
    proof = {key: json.loads(data) for key, data in receipts.items()}
    width, width_fields = checked_width_changes(fit, proof["width"])
    command, command_fields = checked_command_changes(fit, proof["command"])
    run, run_fields = checked_run_changes(fit, proof["run"])
    qsf, hip_fields, report_sha, paths = hip_qsf(control, fit[QSF])
    predecessor = {**fit_plan["base_id_preimage"], "parent": C8}
    if (proof["joined"]["variants"]["8"]["base_id"] != C8 or proof["joined"]["misses_50ms"] != 0 or
            proof["joined"]["variants"]["16"]["base_id"] != identity_digest({**predecessor, **width_fields})):
        raise ValueError("the joined replay is not bound to the exact C8 width cut")
    if (proof["hip"]["base_id"] != identity_digest({**predecessor, **hip_fields}) or
            proof["hip"]["sta_report_sha256"] != report_sha or proof["hip"]["control_paths"] != paths):
        raise ValueError("the fitted C8 observations do not bind the HIP override")

    changes = {**width, **command, **run}
    if len(changes) != len(width) + len(command) + len(run) or QSF in changes:
        raise ValueError("C8 timing and performance changes have overlapping sources")
    fit[QSF] = qsf
    receipt_hashes = {name: digest(receipts[key]) for key, name in RECEIPTS.items()}
    identity = {**predecessor, **width_fields, **command_fields, **run_fields, **hip_fields,
                "p4_component_receipts_sha256": receipt_hashes}
    base = write_decks(output, decks, changes, identity)
    plans = {name: checked_deck(output / name, base)[0] for name in decks}
    if any(plan["base_id_preimage"] != identity for plan in plans.values()):
        raise ValueError("staged C8 successor has an inconsistent identity")
    evidence = {"scope": "source-bound C8 successor assembled from independently checked timing and performance cuts",
                "parent_base_id": C8, "base_id": base, "physical_hardware": False,
                "component_receipts_sha256": receipt_hashes,
                "changed_rtl_sha256": {path: digest(data) for path, data in changes.items()},
                "quartus_fit_qsf_sha256": digest(qsf),
                "preparation_sha256": {name: digest((output / name / "preparation.json").read_bytes()) for name in decks}}
    (output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    stage(args.control, args.output)
