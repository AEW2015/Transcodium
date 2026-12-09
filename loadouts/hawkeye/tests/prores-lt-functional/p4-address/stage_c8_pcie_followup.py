#!/usr/bin/env python3
"""Stage the P4 C2H private write cut and place two measured HIP captures."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_c2h_private_write import BASE, C2H, DIRECTED, checked_sources


QSF = f"{PROJECT}.qsf"
ROUTED = HERE / "c8-local-boundaries-routed-fit.json"
HIP_TARGETS = ("pcie|application|rx_sample[99]", "pcie|application|rx_valid_q")


def stage(control, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    preparation, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if fit.keys() != model.keys() or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("P4 control model and fit sources differ")

    routed_bytes = ROUTED.read_bytes()
    routed = json.loads(routed_bytes)
    hip = routed["additional_paths"]["hip"]
    observed = {row["target"].removesuffix("~DUPLICATE") for row in hip["clock_pair_negative_rows"]}
    if (routed["base_id"] != BASE or not routed["compile_pass"] or not hip["related_clock_census_complete"] or
            routed["fit_preparation_sha256"] != digest((control / "fit-project" / "preparation.json").read_bytes()) or
            routed["critical_pcie_enable_path"]["capture_pin"] != "ena" or
            hip["clock_pair_negative_total"] != len(HIP_TARGETS) or observed != set(HIP_TARGETS)):
        raise ValueError("the targeted changes differ from the measured P4 routes")

    changes = checked_sources(fit[C2H])
    placement = ["\n# Periphery placement for the two residual direct HIP setup paths.\n"]
    for target in HIP_TARGETS:
        assignment = (f"set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON "
                      f"-to {{{target}}} -entity {PROJECT}\n")
        if assignment.encode() in fit[QSF]:
            raise ValueError(f"duplicate periphery placement assignment for {target}")
        placement.append(assignment)
    fit[QSF] += "".join(placement).encode()

    identity = {**preparation["base_id_preimage"], "parent": BASE,
                "quartus_qsf_sha256": digest(fit[QSF]),
                "p4_c2h_width_source_sha256": {**preparation["base_id_preimage"]["p4_c2h_width_source_sha256"],
                                               C2H: digest(changes[C2H])},
                "p4_c2h_private_write_sha256": digest(changes[C2H]),
                "p4_c2h_private_write_receipt_sha256": digest(DIRECTED.read_bytes()),
                "p4_routed_parent_receipt_sha256": digest(routed_bytes),
                "p4_current_hip_targets": list(HIP_TARGETS)}
    base = write_decks(output, decks, changes, identity)
    for name in decks:
        checked_deck(output / name, base)
    result = {"scope": "P4 C2H reset fanout and measured PCIe HIP captures, paired source staging",
              "base_id": base, "parent_base_id": BASE, "physical_hardware": False, "routed_timing_measured": False,
              "preparation_sha256": {name: digest((output / name / "preparation.json").read_bytes()) for name in decks}}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return base


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(stage(args.control, args.output))
