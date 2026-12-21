#!/usr/bin/env python3
"""Stage fit-only placement optimization on measured P4 HIP captures."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest


BASE = "c4d2c97109cbd9131c56eb1cdab46721aabcc048196b6e4048e3f7841cca5450"
QSF = f"{PROJECT}.qsf"
TIMING = HERE / "hip-capture-45b9-timing.json"
TIMING_SHA = "a2048580135c584800f0191788565f81cb0138b48fc41bf7e0ab2ef945335f1f"
PREPARATIONS = {
    "fit-project": "354b7b74580fd040a46c7f46bb7089431b236e6ee8d1c7c18ed5b4b10f2c6fd9",
    "model-project": "68e76a23e4f8daf2e8da9a98a7832d3a6f8cf3f744b556ae934dd3e2c833a340",
}


def stage(control, output):
    timing = TIMING.read_bytes()
    if digest(timing) != TIMING_SHA:
        raise ValueError("the exact 45b9 HIP path receipt changed")
    report = json.loads(timing)
    captures = sorted(row["capture"] for row in report["captures"] if row["logic_levels"] == 0 and row["slack_ns"] < 0)
    if len(captures) != 7 or any(not re.fullmatch(r"payload_dma\|rx_sample_tlp\[\d+\]", target) for target in captures):
        raise ValueError("the receipt must identify seven exact direct TLP captures")

    decks = {}
    for name, expected in PREPARATIONS.items():
        project = control / name
        preparation = (project / "preparation.json").read_bytes()
        if digest(preparation) != expected:
            raise ValueError(f"expected the exact P4 {name}")
        manifest, sources = checked_deck(project, BASE)
        decks[name] = preparation, manifest, sources

    control_prep, manifest, fit_sources = decks["fit-project"]
    control_qsf = fit_sources[QSF]
    assignments = []
    for target in captures:
        if target.encode() in control_qsf:
            raise ValueError(f"the capture already has a fit setting: {target}")
        assignments.append("set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON "
                           f"-to {{{target}}} -entity {PROJECT}\n")
    overlay = "\n# Direct HIP TLP captures measured in the 45b9 setup report.\n" + "".join(assignments)
    fit_qsf = control_qsf + overlay.encode()
    fit_sources[QSF] = fit_qsf
    manifest["direct_files"][QSF] = digest(fit_qsf)
    fit_prep = (json.dumps(manifest, indent=2) + "\n").encode()
    decks["fit-project"] = fit_prep, manifest, fit_sources

    output.mkdir()
    for name, (preparation, _, sources) in decks.items():
        project = output / name
        for relative, data in sources.items():
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (project / "preparation.json").write_bytes(preparation)
        checked_deck(project, BASE)

    evidence = {"base_id": BASE, "reference_base_id": report["base_id"], "capture_targets": captures,
                "previous_timing_report_sha256": report["timing_report_sha256"],
                "control_fit_qsf_sha256": digest(control_qsf), "fit_qsf_sha256": digest(fit_qsf),
                "control_fit_preparation_sha256": digest(control_prep), "fit_preparation_sha256": digest(fit_prep),
                "model_preparation_sha256": PREPARATIONS["model-project"]}
    receipt = output / "hip-capture-placement.json"
    receipt.write_text(json.dumps(evidence, indent=2) + "\n")
    print(receipt)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.control.resolve(), args.output.resolve())
