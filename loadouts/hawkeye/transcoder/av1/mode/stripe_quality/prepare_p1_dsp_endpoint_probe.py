#!/usr/bin/env python3
"""Prepare a routed-DSP probe from a verified Fitter inventory and exact timing reports."""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import re

from inventory_p1_idct_dsp_binding import PROJECT, packing_rows, sha


BASE = "a43436fe93f7a2495dd28f3c653ceb51fb749eb6b28c62fd24ec472b8e86da93"
FOCUS = (
    ("forward", "tile1-luma", 24, "tile1-luma-vector-to-operands-0-setup", "tile1-luma-dsp-sum-to-state-0-hold"),
    ("forward", "tile0-chroma", 4, "tile0-chroma-stage-to-operands-1-setup", "tile0-chroma-dsp-sum-to-state-3-hold"),
    ("inverse", "tile0-luma", 1, "0-state-to-select-0-setup", None),
)
INPUT_PORTS = {"ax": "AX/CoefSelA", "ay": "AY/ScanIn", "az": "AZ", "bx": "BX/CoefSelB", "by": "BY/ScanIn", "bz": "BZ"}
DUPLICATE = r"(?:~(?:DUPLICATE_?\d*|_Duplicate_?\d*(?:DUPLICATE_?\d*)?))?"


def packed_registers(prefix, field):
    pattern = re.compile(r"butterflies\[(\d+)\]\.operand_(weight_a|weight_b|a|b|kind)\[(\d+)(?:\.\.(\d+))?\](" + DUPLICATE + r")")
    if field in ("unregistered", "--"):
        return []
    registered = []
    for atom in field.split(", "):
        match = pattern.fullmatch(atom.removeprefix(prefix + "|"))
        if not atom.startswith(prefix + "|") or not match:
            raise ValueError(f"unexpected packed register mapping in the selected DSP lane: {atom}")
        lane, role, lower, upper, suffix = match.groups()
        end = int(upper) if upper is not None else int(lower)
        if not int(lower) <= end <= 31:
            raise ValueError(f"invalid packed input register range: {atom}")
        registered.extend(f"{prefix}|butterflies[{lane}].operand_{role}[{bit}]{suffix}"
                          for bit in range(int(lower), end + 1))
    return sorted(set(registered))


def exact_report(path, macro, direction):
    payload = path.read_bytes()
    text = payload.decode()
    launch, = re.findall(r"^; From Node\s*;\s*(.*?)\s*;", text, re.M)
    capture, = re.findall(r"^; To Node\s*;\s*(.*?)\s*;", text, re.M)
    pins = []
    for line in text.splitlines():
        if not line.startswith(";") or "MPDSP" not in line:
            continue
        row = [field.strip() for field in line.split(";")[1:-1]]
        if len(row) != 8 or not re.fullmatch(r"MPDSP_X\d+_Y\d+_N\d+", row[5]):
            continue
        name = row[7]
        if name.startswith(macro + "|"):
            raw = re.fullmatch(r"([a-z]+)\[(\d+)\]", name[len(macro) + 1:])
            if raw:
                pins.append((name, raw[1], int(raw[2]), row[5], row[3]))
    if direction == "ingress":
        candidates = {pin[:-1] for pin in pins if pin[1] in INPUT_PORTS and pin[-1] == "IC"}
    else:
        candidates = {pin[:-1] for pin in pins if pin[1] in ("resulta", "resultb") and pin[-1] == "uTco"}
    if len(candidates) != 1:
        raise ValueError(f"expected one archived physical DSP data pin in {path.name}")
    pin, port, bit, site = next(iter(candidates))
    clocks = sorted({entry[0] for entry in pins if entry[1] == "clk" and entry[3] == site})
    if len(clocks) != 1:
        raise ValueError(f"the archive lacks one observed DSP clock pin in {path.name}")
    return {"archive": path.name, "archive_sha256": sha(payload), "launch": launch, "capture": capture,
            "pin": pin, "port": port, "bit": bit, "site": site, "clock_pin": clocks[0]}


def prepare(campaign):
    fit = campaign / "paired/fit-project"
    inventory_path = campaign / "dsp-inventory/inventory.json"
    inventory = json.loads(inventory_path.read_bytes())
    preparation = (fit / "preparation.json").read_bytes()
    raw_fit = (fit / "output_files" / f"{PROJECT}.fit.rpt").read_bytes()
    raw_sta = (fit / "output_files" / f"{PROJECT}.sta.rpt").read_bytes()
    if (inventory["base_id"] != BASE or json.loads(preparation)["expected_base_id"] != BASE or inventory["stage"] != "routed" or
            inventory["preparation_sha256"] != sha(preparation) or inventory["fitter_report_sha256"] != sha(raw_fit) or
            inventory["sta_report_sha256"] != sha(raw_sta) or inventory["macros"] != packing_rows(raw_fit, ("forward", "inverse"))):
        raise ValueError("the selected preparation and frozen Fitter/TimeQuest macro inventory differ")
    identified = {(row["transform"], row["scope"], row["lane"]): row for row in inventory["macros"]}
    results = []
    for transform, scope, lane, incoming_file, outgoing_file in FOCUS:
        selected = identified[transform, scope, lane]
        macro = selected["macro"]
        prefix = macro.rsplit("|", 1)[0]
        reports = campaign / "signoff" / ("fdct-paths" if transform == "forward" else "idct-paths")
        ingress = exact_report(reports / (incoming_file + ".rpt"), macro, "ingress")
        fields = selected["packed_input_register_fields"]
        port = INPUT_PORTS[ingress["port"]]
        proven_port_members = packed_registers(prefix, fields[port])
        if ingress["capture"] not in proven_port_members or not ingress["launch"].startswith(prefix + "|"):
            raise ValueError("archived ingress capture differs from the Fitter's port mapping")
        operands = sorted({name for field in fields.values() for name in packed_registers(prefix, field)})
        output_register = selected["logical_output_register"]
        stem, low, high = re.fullmatch(r"(.*\.result_sum)\[(\d+)\.\.(\d+)\]", output_register).groups()
        sums = [f"{stem}[{bit}]" for bit in range(int(low), int(high) + 1)]
        egress = None
        if outgoing_file is not None:
            egress = exact_report(reports / (outgoing_file + ".rpt"), macro, "egress")
            if (egress["site"] != ingress["site"] or egress["launch"] not in sums or
                    not egress["capture"].startswith(f"{prefix}|butterflies[{lane}].coefficients[")):
                raise ValueError("archived egress is not the matching physical DSP and lane")
        results.append({"transform": transform, "scope": scope, "lane": lane, "macro": macro,
                        "observed_ingress": ingress, "observed_egress": egress,
                        "fitter_packed_operands": operands, "fitter_packed_sums": sums})
    return {"scope": "Selected archived packed-DSP endpoint witnesses and database query inputs", "base_id": BASE,
            "preparation_sha256": sha(preparation), "inventory_sha256": sha(inventory_path.read_bytes()),
            "fitter_report_sha256": sha(raw_fit), "sta_report_sha256": sha(raw_sta),
            "observed_internal_arcs": False, "lanes": results}


def write_probe(data, output):
    output.mkdir(mode=0o700)
    (output / "focus.json").write_text(json.dumps(data, indent=2) + "\n")
    with (output / "focus.tsv").open("x", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerow(("case", "macro", "site", "ingress_launch", "ingress_capture", "ingress_pin",
                         "egress_launch", "egress_capture", "egress_pin", "packed_operands", "packed_sums"))
        for lane in data["lanes"]:
            ingress, egress = lane["observed_ingress"], lane["observed_egress"]
            writer.writerow((f"{lane['transform']}-{lane['scope']}-{lane['lane']}", lane["macro"], ingress["site"],
                             ingress["launch"], ingress["capture"], ingress["pin"],
                             *(egress[key] if egress else "" for key in ("launch", "capture", "pin")),
                             ",".join(lane["fitter_packed_operands"]), ",".join(lane["fitter_packed_sums"])))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_probe(prepare(args.campaign), args.output)
