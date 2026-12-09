#!/usr/bin/env python3
"""Inventory q116 transform packing from an exact Fitter report."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import json
from pathlib import Path
import re


PROJECT = "hawkeye_prores_av1_fit"
SCOPE = re.compile(
    r"(?P<prefix>codec_region\|codec\|stage\|source\|stripe_encoder\|packet\|frame_encoder\|"
    r"tiles\[(?P<tile>[01])\]\.engine\|tile\|(?P<plane>luma|chroma)\|engine\|scanned\|"
    r"reconstruction\|transform\|(?P<transform>inverse_transform|encode_transform\|transform)"
    r"\|core\|(?P<direction>inverse|forward)\.butterfly)\|add_\d+~DATAOUTA0"
)
PIN_COLUMNS = ("AX/CoefSelA", "AY/ScanIn", "AZ", "BX/CoefSelB", "BY/ScanIn", "BZ")
PACKING = {"inverse": ("inverse_transform", "idct_multiplier_width", 17, 14),
           "forward": ("encode_transform|transform", "fdct_multiplier_width", 18, 15)}


def sha(data):
    return sha256(data).hexdigest()


def packing_rows(fitter, directions):
    packing = {}
    columns = ()
    for line in fitter.decode().splitlines():
        fields = tuple(field.strip() for field in line.split(";")[1:-1])
        if fields[:3] == ("Name", "Mode", "Register Usage") and "Output Register" in fields:
            columns = fields
        if not columns or len(fields) != len(columns):
            continue
        match = SCOPE.fullmatch(fields[0])
        if not match:
            continue
        direction = match["direction"]
        if match["transform"] != PACKING[direction][0]:
            raise ValueError(f"wrong transform pipeline in {fields[0]}")
        if direction not in directions:
            continue
        row = dict(zip(columns, fields, strict=True))
        node = row["Name"]
        output = row["Output Register"]
        upper = 32 if direction == "forward" and match["plane"] == "chroma" else 31
        pattern = re.escape(match["prefix"]) + rf"\|butterflies\[(\d+)\]\.result_sum\[11\.\.{upper}\]"
        lane = re.fullmatch(pattern, output)
        if (node in packing or not lane or row["Mode"] != "Sum of two 18x18" or
                row["Uses Output Adder Chain"] != "no"):
            raise ValueError(f"unexpected packed {direction}-DCT macro or sum mapping at {node}")
        packing[node] = {
            "transform": direction, "scope": f"tile{match['tile']}-{match['plane']}",
            "lane": int(lane[1]), "macro": node,
            "logical_output_register": output, "mode": row["Mode"],
            "packed_input_register_fields": {port: row[port] for port in PIN_COLUMNS},
        }

    for direction in directions:
        for tile in (0, 1):
            for plane, lanes in (("luma", 32), ("chroma", 16)):
                scope = f"tile{tile}-{plane}"
                mapped = sorted(row["lane"] for row in packing.values()
                                if row["scope"] == scope and row["transform"] == direction)
                if mapped != list(range(lanes)):
                    raise ValueError(f"incomplete {direction} packed DSP inventory in {scope}")
    return sorted(packing.values(), key=lambda row: (row["transform"], row["scope"], row["lane"]))


def inventory(fit, witness, directions=("inverse",), planning=False):
    receipt = json.loads(witness.read_text())
    preparation = (fit / "preparation.json").read_bytes()
    prepared = json.loads(preparation)
    folder = fit / "output_files"
    fitter_name = f"{PROJECT}.fit.plan.rpt" if planning else f"{PROJECT}.fit.rpt"
    fitter = (folder / fitter_name).read_bytes()
    fitter_sha = sha(fitter)
    preparation_sha = sha(preparation)
    if prepared["expected_base_id"] != receipt["base_id"]:
        raise ValueError("the preparation differs from the selected q116 base")
    for direction in directions:
        _, key, data_bits, weight_bits = PACKING[direction]
        width = prepared["base_id_preimage"][key]
        if (width["data_bits"], width["weight_bits"]) != (data_bits, weight_bits):
            raise ValueError(f"unexpected q116 {direction} multiplier widths")

    if planning:
        if (receipt["preparation_sha256"]["fit-project"] != preparation_sha or
                not fitter.startswith(f"Fitter Plan Stage Report for {PROJECT}\n".encode())):
            raise ValueError("the planning report or preparation differs from the selected q116 profile")
        evidence = {"profile_sha256": sha(witness.read_bytes()), "planner_report_sha256": fitter_sha}
    else:
        sta = (folder / f"{PROJECT}.sta.rpt").read_bytes()
        fitter_digests = {value for value in (
            receipt.get("fit_report_sha256"),
            receipt.get("final_inverse_dsp_mapping", {}).get("fit_report_sha256"),
        ) if value is not None}
        if (preparation_sha != receipt["preparation_sha256"] or
                fitter_digests != {fitter_sha} or sha(sta) != receipt["sta_report_sha256"]):
            raise ValueError("the preparation, Fitter or TimeQuest report differs from the frozen routed receipt")
        evidence = {"routed_receipt_sha256": sha(witness.read_bytes()),
                    "fitter_report_sha256": fitter_sha, "sta_report_sha256": sha(sta)}
    return {
        "scope": "Quartus q116 transform DSP register packing inventory",
        "base_id": receipt["base_id"], "preparation_sha256": preparation_sha,
        "stage": "planning" if planning else "routed", **evidence,
        "timequest_register_aliases_resolved": False, "routed_arcs_verified": False,
        "macros": packing_rows(fitter, directions),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fit_project", type=Path)
    parser.add_argument("witness", type=Path, help="routed receipt, or paired profile.json with --plan")
    parser.add_argument("output", type=Path)
    parser.add_argument("--transform", choices=("inverse", "forward", "both"), default="inverse")
    parser.add_argument("--plan", action="store_true", help="inventory the Fitter Plan report")
    args = parser.parse_args()
    directions = ("inverse", "forward") if args.transform == "both" else (args.transform,)
    result = inventory(args.fit_project, args.witness, directions, args.plan)
    args.output.mkdir(mode=0o700)
    (args.output / "inventory.json").write_text(json.dumps(result, indent=2) + "\n")
    for direction in directions:
        if args.plan:
            name = f"{direction}-planned-macros.tsv"
        else:
            name = "macro-candidates.tsv" if direction == "inverse" else "fdct-macro-candidates.tsv"
        with (args.output / name).open("x", newline="") as file:
            writer = csv.writer(file, delimiter="\t", lineterminator="\n")
            fields = ("scope", "lane", "macro", "logical_output_register")
            writer.writerow(("scope", "lane", "planned_macro", "planned_logical_output_register") if args.plan else fields)
            for row in result["macros"]:
                if row["transform"] == direction:
                    writer.writerow(tuple(row[key] for key in fields))


if __name__ == "__main__":
    main()
