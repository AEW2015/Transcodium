#!/usr/bin/env python3
"""Prepare exact primitive DSP cases from a frozen routed transform inventory."""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path

from inventory_p1_idct_dsp_binding import PROJECT, packing_rows, sha
from prepare_p1_dsp_endpoint_probe import FOCUS


def case_name(row):
    return f"{row['transform']}-{row['scope']}-{row['lane']}"


def prepare(fit, mapped, output, *, witness=None, selected=None, all_cases=False):
    inventory_bytes = mapped.read_bytes()
    frozen = json.loads(inventory_bytes)
    preparation = (fit / "preparation.json").read_bytes()
    reports = fit / "output_files"
    fitter = (reports / f"{PROJECT}.fit.rpt").read_bytes()
    sta = (reports / f"{PROJECT}.sta.rpt").read_bytes()
    seals = {"preparation_sha256": sha(preparation), "fitter_report_sha256": sha(fitter), "sta_report_sha256": sha(sta)}
    macros = packing_rows(fitter, ("forward", "inverse"))
    if (frozen["stage"] != "routed" or frozen["base_id"] != json.loads(preparation)["expected_base_id"] or
            any(frozen[name] != digest for name, digest in seals.items()) or frozen["macros"] != macros):
        raise ValueError("the routed DSP inventory differs from the exact project reports")
    sites = {}
    if witness is not None:
        archived = json.loads(witness.read_text())
        if (archived["base_id"] != frozen["base_id"] or archived["inventory_sha256"] != sha(inventory_bytes) or
                any(archived[name] != digest for name, digest in seals.items())):
            raise ValueError("the prior focused DSP witness differs from this routed database")
        sites = {case_name(row): (row["macro"], row["observed_ingress"]["site"]) for row in archived["lanes"]}
    labels = {case_name(row): row["macro"] for row in macros}
    selection = list(labels) if all_cases else selected or [f"{direction}-{scope}-{lane}" for direction, scope, lane, *_ in FOCUS]
    if len(selection) != len(set(selection)) or any(label not in labels for label in selection):
        raise ValueError("expected unique case names from the routed macro list")
    manifest = []
    for label in selection:
        macro, site = sites.get(label, (labels[label], ""))
        if macro != labels[label]:
            raise ValueError(f"archived physical site no longer identifies the fitted macro for {label}")
        manifest.append((label, macro, site))
    output.mkdir(mode=0o700)
    cases = output / "primitive-cases.tsv"
    with cases.open("x", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerow(("case", "macro", "archived_site"))
        writer.writerows(manifest)
    receipt = {"scope": "Exact routed DSP primitive query selection", "base_id": frozen["base_id"], **seals,
               "inventory_sha256": sha(inventory_bytes), "case_selection": selection,
               "witness_sha256": sha(witness.read_bytes()) if witness else None,
               "primitive_cases_sha256": sha(cases.read_bytes()), "routed_primitive_paths_verified": False}
    (output / "primitive-cases.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fit_project", type=Path)
    parser.add_argument("routed_inventory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--witness", type=Path, help="frozen endpoint receipt with physically observed DSP sites")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true", help="select all 192 packed DSP macros")
    scope.add_argument("--select", action="append", help="select a specific case such as forward-tile1-luma-24")
    args = parser.parse_args()
    prepare(args.fit_project, args.routed_inventory, args.output, witness=args.witness, selected=args.select, all_cases=args.all)
