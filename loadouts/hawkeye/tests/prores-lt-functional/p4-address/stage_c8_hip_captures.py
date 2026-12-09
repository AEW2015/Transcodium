#!/usr/bin/env python3
"""Stage a fit-only change for C8's measured HIP link and RX captures."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from test_c2h_burst_width import C8


QSF = f"{PROJECT}.qsf"
TOP = f"{PROJECT}.sv"
LAUNCH = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg"
CAPTURES = {"pcie|link_up_sync", "payload_dma|rx_sample_error"}
PLACEMENT = "PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION"


def report_paths(report):
    paths = []
    for block in re.split(r"^Path #\d+: Setup slack is ", report.decode(), flags=re.M)[1:]:
        lines = ([field.strip() for field in line.strip(';').split(';')] for line in block.splitlines()
                 if line.startswith(';'))
        labels = {}
        arrivals = []
        for cells in lines:
            if len(cells) == 2:
                labels[cells[0]] = cells[1]
            elif len(cells) >= 3 and cells[0] in ("Setup Relationship", "Number of Logic Levels"):
                labels[cells[0]] = cells[1] or cells[2]
            elif len(cells) == 8 and cells[-1].startswith(("pcie|", "payload_dma|")):
                arrivals.append(cells)
        capture = labels.get("To Node", "")
        logical = capture.split("~DUPLICATE", 1)[0]
        if labels.get("From Node") != LAUNCH or logical not in CAPTURES:
            continue
        slack = float(block.split(maxsplit=1)[0])
        if slack >= 0 or labels["Setup Relationship"] != "4.000":
            continue
        hip, = {(path[5], path[7].rsplit('|', 1)[1]) for path in arrivals if path[3] == "uTco"}
        cell, = {path[5] for path in arrivals if path[7] == f"{capture}|asdata"}
        paths.append({"capture": capture, "physical_register": cell, "hip_cell": hip[0], "hip_output": hip[1],
                      "setup_slack_ns": slack, "logic_levels": int(labels["Number of Logic Levels"])})
    expected = {("pcie|link_up_sync", "dl_up", 0), ("pcie|link_up_sync~DUPLICATE", "dl_up", 0),
                ("payload_dma|rx_sample_error~DUPLICATE", "rx_st_err[2]", 1)}
    if len(paths) != len(expected) or {(row["capture"], row["hip_output"], row["logic_levels"]) for row in paths} != expected:
        raise ValueError("routed report did not identify the exact C8 HIP misses")
    return paths


def hip_qsf(control, control_qsf):
    evidence = json.loads((HERE / "c8-routed-audit.json").read_text())
    routed = (control / "fit-project" / "output_files" / f"{PROJECT}.sta.rpt").read_bytes()
    if evidence["base_id"] != C8 or digest(routed) != evidence["sta_report_sha256"]:
        raise ValueError("expected the exact C8 routed timing report")
    paths = report_paths(routed)
    for name in CAPTURES:
        if f"{{{name}}}".encode() in control_qsf:
            raise ValueError(f"existing location or instance setting for {name}")
    overlay = "\n# C8 HIP-to-fabric capture paths from the routed setup report.\n"
    for name in sorted(CAPTURES):
        overlay += f"set_instance_assignment -name {PLACEMENT} ON -to {{{name}}} -entity {PROJECT}\n"
    candidate_qsf = control_qsf + overlay.encode()
    return candidate_qsf, {"quartus_qsf_sha256": digest(candidate_qsf),
                           "p4_hip_capture_optimization_targets": sorted(CAPTURES)}, digest(routed), paths


def stage(control, output):
    decks = {name: checked_deck(control / name, C8) for name in ("model-project", "fit-project")}
    fit_plan, fit = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fit) or any(fit[name] != model[name] for name in fit if name != QSF):
        raise ValueError("C8 fit and model RTL differ")
    control_qsf = fit[QSF]
    fit[QSF], identity_fields, report_hash, paths = hip_qsf(control, control_qsf)
    identity = {**fit_plan["base_id_preimage"], "parent": C8, **identity_fields}
    base = write_decks(output, decks, {}, identity)
    for kind, (_, sources) in decks.items():
        _, staged = checked_deck(output / kind, base)
        if any(staged[path] != data for path, data in sources.items() if path != TOP):
            raise ValueError("the HIP experiment changed a source outside the fit-only override")
    receipt = {"scope": "C8 fit-only HIP capture optimization driven by observed violations", "base_id": base,
               "parent_base_id": C8, "physical_hardware": False, "routed_timing_verified": False,
               "sta_report_sha256": report_hash, "launch": LAUNCH, "control_paths": paths,
               "instance_assignment": PLACEMENT, "targets": sorted(CAPTURES),
               "parent_fit_qsf_sha256": digest(control_qsf), "fit_qsf_sha256": digest(fit[QSF]),
               "model_qsf_sha256": digest(model[QSF])}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    stage(args.control, args.output)
