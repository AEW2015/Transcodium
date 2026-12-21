#!/usr/bin/env python3
"""Validate a V6 direct HIP post-fit audit and account for all V5 endpoints."""

import argparse
import csv
from hashlib import file_digest
import json
from pathlib import Path
import re


CORNERS = {"Slow 900mV 0C Model", "Slow 900mV 100C Model", "Fast 900mV 0C Model", "Fast 900mV 100C Model"}
CHECKS = {"setup", "hold"}
SOURCE = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg"
LAUNCH_CLOCK = "pcie|endpoint|native_hip|pld_clk"
CAPTURE_CLOCK = "pcie|endpoint|native_hip|wys~CORE_CLK_OUT"
ERROR_NODE = "pcie|application|rx_error_q"
ERROR_PORTS = {f"rx_st_err[{lane}]" for lane in range(4)}
PATH_HEADER = re.compile(r"(?m)^Path #\d+: (Setup|Hold) slack is ([-\d.]+)")
SITE = r"FF_X(\d+)_Y(\d+)_N\d+"
ALIAS = re.compile(r"~DUPLICATE\d*$")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def table(path):
    with path.open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def inventory(path):
    settings = {"location": {}, "optimization": {}, "region": {}}
    for line in path.read_text().splitlines():
        kind, name, selected = line.split("\t")
        check(name not in settings[kind], f"duplicate {kind} on {name}")
        settings[kind][name] = selected
    check(len(settings["location"]) == 44 and len(settings["optimization"]) == 4 and not settings["region"],
          "V6 settings inventory differs")
    return settings


def parse(path, row):
    scope = row["capture"]
    text = path.read_text()
    markers = list(PATH_HEADER.finditer(text))
    check(len(markers) == int(row["paths"]), f"unexpected path count in {path.name}")
    sites, outputs, slacks = set(), set(), []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        block = text[marker.start():end]
        expected_check = row["check"]
        relationship = re.search(r"; " + expected_check.title() + r" Relationship\s*;\s*([-\d.]+)", block)
        endpoint = re.search(r";[^\n]*?(" + SITE + r")[^\n]*?" + re.escape(scope) + r"\|(?:d|asdata)\s*;", block)
        hard_port = re.search(r"uTco[^\n]*?\|wys\|([^\s;]+)", block)
        fields = dict((key, value.strip()) for key, value in re.findall(
            r"(?m)^;\s*(From Node|To Node|Launch Clock|Latch Clock|SDC Exception)\s*;\s*([^;\n]+);", block))
        check(fields == {"From Node": SOURCE, "To Node": scope,
                         "Launch Clock": LAUNCH_CLOCK, "Latch Clock": CAPTURE_CLOCK,
                         "SDC Exception": "No SDC Exception on Path"}
              and marker[1].lower() == expected_check
              and hard_port and endpoint and relationship
              and float(relationship[1]) == (4.0 if expected_check == "setup" else 0.0),
              f"unverified related-clock path in {path.name}")
        sites.add(endpoint[1])
        outputs.add(hard_port[1])
        slacks.append(float(marker[2]))
    check(len(sites) == 1 and (row["logical"] != ERROR_NODE or outputs == ERROR_PORTS),
          f"site or physical HIP RX-error arc coverage differs in {path.name}")
    return sites.pop(), sorted(outputs), min(slacks)


def inside(site, region):
    x, y = map(int, re.fullmatch(SITE, site).groups())
    x0, y0, x1, y1 = map(int, re.fullmatch(r"X(\d+) Y(\d+) X(\d+) Y(\d+)", region).groups())
    return x0 <= x <= x1 and y0 <= y <= y1


def audit(output, settings_path, baseline_path, reference=False):
    settings = inventory(settings_path)
    old = json.loads(baseline_path.read_bytes())
    old_endpoints = set(old["v5_negative_physical_endpoints"])
    check(len(old_endpoints) == 38 and {ALIAS.sub("", name) for name in old_endpoints} <= settings["location"].keys(),
          "baseline physical endpoint list does not close against the V6 capture inventory")
    groups = {}
    for row in table(output / "captures.tsv"):
        capture, logical = row["capture"], row["logical"]
        check(ALIAS.sub("", capture) == logical and logical in settings["location"] and
              row["launch_clock"] == LAUNCH_CLOCK and row["capture_clock"] == CAPTURE_CLOCK,
              f"wrong group or clock attribution for {capture}")
        detail = output / row["report"]
        check(detail.parent == output and detail.suffix == ".rpt", "unexpected path in timing inventory")
        site, ports, slack = parse(detail, row)
        entry = groups.setdefault(capture, {"logical": logical, "site": site, "results": []})
        check(entry["site"] == site, f"physical site varies between corners for {capture}")
        entry["results"].append({"corner": row["corner"], "check": row["check"],
                                 "slack_ns": slack, "hard_outputs": ports, "path_count": int(row["paths"]),
                                 "detail_report_sha256": digest(detail)})
    expected = {(corner, check) for corner in CORNERS for check in CHECKS}
    binding = []
    for capture, data in groups.items():
        check({(row["corner"], row["check"]) for row in data["results"]} == expected and len(data["results"]) == 8,
              f"missing or duplicate setup/hold corners for {capture}")
        canonical = data["logical"]
        actual = data["site"]
        if capture == canonical:
            assigned = settings["location"][canonical]
            if assigned != actual:
                binding.append({"capture": capture, "expected_site": assigned, "site": actual})
        region = settings["region"].get(canonical + "*")
        if region and not inside(actual, region):
            binding.append({"capture": capture, "expected_tile_region": region, "site": actual})
    expected_names = {ALIAS.sub("", name) for name in old_endpoints} if reference else settings["location"].keys()
    check(expected_names <= groups.keys(), "a required canonical capture was not measured")
    failures = table(output / "failing.tsv")
    for row in failures:
        check(row["corner"] in CORNERS and row["check"] in CHECKS and float(row["slack_ns"]) < 0,
              "invalid global direct-path failure row")
    return {
        "scope": "retired V5 reference" if reference else "post-fit residual PCIe direct HIP capture audit",
        "launch_clock": LAUNCH_CLOCK, "capture_clock": CAPTURE_CLOCK,
        "named_corners": sorted(CORNERS), "old_known_negative_endpoints": len(old_endpoints),
        "old_endpoints_still_named": sorted(old_endpoints & groups.keys()),
        "old_physical_aliases_no_longer_named": sorted(old_endpoints - groups.keys()),
        "logical_groups_measured": len(settings["location"]), "physical_captures_measured": len(groups),
        "binding_findings": binding, "settings_binding_pass": not binding and not reference,
        "direct_hip_setup_hold_pass": not failures and not reference, "direct_hip_negative_corner_paths": failures,
        "related_clock_capture_details": groups,
        "settings_inventory_sha256": digest(settings_path), "baseline_endpoint_inventory_sha256": digest(baseline_path),
        "path_table_sha256": digest(output / "captures.tsv"), "failures_table_sha256": digest(output / "failing.tsv"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_directory", type=Path)
    parser.add_argument("settings", type=Path)
    parser.add_argument("v5_endpoint_inventory", type=Path)
    parser.add_argument("--reference", action="store_true", help="record V5 proof without expecting the V6 sites")
    args = parser.parse_args()
    result = audit(args.audit_directory, args.settings, args.v5_endpoint_inventory, args.reference)
    target = args.audit_directory / "validated.json"
    target.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{target} {digest(target)}")
