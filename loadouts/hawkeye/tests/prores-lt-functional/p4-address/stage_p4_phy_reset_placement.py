#!/usr/bin/env python3
"""Constrain the P4 fabric PHY-reset launch register to a measured donor site."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path

from stage_c2h_ar import HERE, PROJECT, checked_deck, digest, write_decks
from stage_pcm_sample_select import BASE


DONOR = "b665d2247c546cd326ca5896abb8e6f8b5d22c6f84eedae39fbcf4430a4a4832"
QSF = f"{PROJECT}.qsf"
STA = f"output_files/{PROJECT}.sta.rpt"
SOURCE = "ddr|bank_a_emif|bank_b_emif|arch|arch_inst|non_hps.core_clks_rsts_inst|reset_sync_pri_sdc_anchor"
TARGET = "ddr|bank_a_emif|bank_b_emif|arch|arch_inst|io_tiles_wrap_inst|io_tiles_inst|tile_gen[0].tile_ctrl_inst~hmc_reg1"
ASSET = "ed_bank_a_bank_b_emif"
P1_ROOT = HERE.parents[4] / "benchmarks/hawkeye"


def phy_path(project, receipt):
    report = (project / STA).read_bytes()
    report_sha = digest(report)
    if report_sha != receipt["sta_report_sha256"]:
        raise ValueError("PHY report does not match its exact routed receipt")
    paths = []
    for block in re.split(r"(?m)^Path #\d+: ", report.decode()):
        setup = re.match(r"Setup slack is (-?\d+\.\d+)", block)
        launch = re.search(r"(?m)^; From Node\s*; ([^;]+)", block)
        capture = re.search(r"(?m)^; To Node\s*; ([^;]+)", block)
        if not (setup and launch and capture and launch[1].strip() == SOURCE and capture[1].strip() == TARGET):
            continue
        fields = ([part.strip() for part in line.strip(";").split(";")] for line in block.splitlines()
                  if line.startswith(";"))
        elements = [row for row in fields if len(row) == 8]
        launches = {row[5] for row in elements if row[-1] == f"{SOURCE}|q" and row[3] == "uTco"}
        captures = {row[5] for row in elements if row[-1] == TARGET and row[3] == "uTsu"}
        relationship = re.search(r"; Setup Relationship\s*;\s*5\.000\s*;", block)
        if len(launches) != 1 or len(captures) != 1 or not relationship:
            raise ValueError("PHY reset register sites or the 5 ns setup relationship did not bind")
        source_site, = launches
        target_site, = captures
        paths.append({"setup_slack_ns": float(setup[1]), "launch_site": source_site,
                      "capture_site": target_site, "sta_report_sha256": report_sha})
    if not paths:
        raise ValueError("the exact generated PHY reset path did not appear in the routed report")
    return min(paths, key=lambda row: row["setup_slack_ns"])


def measured_phy_overlay(control_fit, donor_fit, current, route):
    donor = json.loads((P1_ROOT / "blackmagic-lt-p1-run-prefix-fit.json").read_text())
    proof = run_path(str(HERE.parent / "audit_timing.py"))
    verify = proof["verify_sources"]
    if (current["base_id"] != verify(control_fit, route) or
            donor["base_id"] != verify(donor_fit, "p1") or donor["base_id"] != DONOR or
            not donor["routed_timing_pass"] or current["device"] != donor["device"]):
        raise ValueError("expected the exact camera fit and positive Arria 10 donor")
    manifests = [json.loads((path / "preparation.json").read_text()) for path in (control_fit, donor_fit)]
    if manifests[0]["external_assets"][ASSET] != manifests[1]["external_assets"][ASSET]:
        raise ValueError("the candidate and donor do not use the same generated Bank A EMIF asset")
    control, positive = phy_path(control_fit, current), phy_path(donor_fit, donor)
    if (control["setup_slack_ns"] >= 0 or positive["setup_slack_ns"] != 0.366 or
            control["capture_site"] != positive["capture_site"] or
            not re.fullmatch(r"FF_X\d+_Y\d+_N\d+", positive["launch_site"])):
        raise ValueError("no positive measured donor for the same generated PHY register and sink site")
    qsf = re.sub(r"(?m)^set_global_assignment -name LAST_QUARTUS_VERSION .*\n", "", (control_fit / QSF).read_text())
    if SOURCE in qsf or f"set_location_assignment {positive['launch_site']} " in qsf:
        raise ValueError("a conflicting reset anchor or donor site assignment is already present")
    setting = f"set_location_assignment {positive['launch_site']} -to {{{SOURCE}}}"
    qsf = (qsf + "\n# Bank A PHY reset launch site from the timing-positive b665 fit.\n" + setting + "\n").encode()
    return qsf, {"parent_base_id": current["base_id"], "donor_base_id": DONOR,
                 "emif_asset": manifests[0]["external_assets"][ASSET],
                 "launch": SOURCE, "capture": TARGET, "control": control, "donor": positive,
                 "location_assignment": setting, "fit_qsf_sha256": digest(qsf)}


def phy_overlay(control_fit, donor_fit):
    current = json.loads((HERE / "c8-successor-routed-fit.json").read_text())
    qsf, evidence = measured_phy_overlay(control_fit, donor_fit, current, "p4")
    if evidence["parent_base_id"] != BASE or evidence["control"]["setup_slack_ns"] != -0.113:
        raise ValueError("expected the exact P4 PHY launch path")
    return qsf, evidence


def stage(control, donor_fit, output):
    decks = {name: checked_deck(control / name, BASE) for name in ("fit-project", "model-project")}
    prep, fitted = decks["fit-project"]
    _, model = decks["model-project"]
    if set(model) != set(fitted) or any(fitted[name] != model[name] for name in fitted if name != QSF):
        raise ValueError("the exact P4 model and fit RTL differ")
    fitted[QSF], evidence = phy_overlay(control / "fit-project", donor_fit)
    identity = {**prep["base_id_preimage"], "parent": BASE, "quartus_qsf_sha256": evidence["fit_qsf_sha256"],
                "p4_phy_reset_placement": evidence}
    base = write_decks(output, decks, {}, identity)
    result = {"scope": "fit-only P4 Bank A EMIF reset-FF site from positive routed donor", "base_id": base,
              "physical_hardware": False, "routed_timing_verified": False, **evidence}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("control", "donor_fit", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--p1-routed-receipt", type=lambda value: Path(value).resolve(),
                        help="emit a fit-only QSF overlay for an exact routed P1 candidate")
    args = parser.parse_args()
    if args.p1_routed_receipt is None:
        stage(args.control, args.donor_fit, args.output)
    else:
        report = args.p1_routed_receipt.read_bytes()
        qsf, evidence = measured_phy_overlay(args.control / "fit-project", args.donor_fit, json.loads(report), "p1")
        args.output.mkdir()
        (args.output / QSF).write_bytes(qsf)
        receipt = {"scope": "fit-only P1 Bank A EMIF reset placement overlay",
                   "physical_hardware": False, "routed_timing_verified": False,
                   "control_routed_receipt_sha256": digest(report), **evidence}
        (args.output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
        print(args.output / "result.json")
