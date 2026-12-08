#!/usr/bin/env python3
"""Bind the routed and named camera timing receipts to a compiled P1 or P4 deck."""

from argparse import ArgumentParser
from csv import DictReader
from hashlib import sha256, file_digest
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess


HERE = Path(__file__).resolve().parent
QUARTUS = HERE.parents[1] / "quartus"
PROJECT = "hawkeye_prores_av1_fit"
DEVICE = "10AX048E4F29E3SG"
CORNERS = {f"{speed} 900mV {temp}C Model" for speed in ("Slow", "Fast") for temp in (0, 100)}
CHECKS = ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width")
SUMMARY = re.compile(r"^Type\s+: (Setup|Hold|Recovery|Removal|Minimum Pulse Width) '([^']+)'\n"
                     r"Slack\s+: (-?\d+\.\d+)\nTNS\s+: (-?\d+\.\d+)\nCorner\s*: ([^\n]+)", re.M)
CAPTURE = re.compile(r"(?m)^set_location_assignment (FF_X\d+_Y\d+_N\d+) -to "
                     r"\{(pcie\|(?:link_up_sync|application\|rx_[^}]+))\}$")
GROUPS = {
    "p1": {"bar-local", "bar-mailbox", "bank-a-write-id", "bank-a-write-control", "bank-a-readback-compare",
           "bank-a-verify-head", "bank-a-verify-stage"},
    "p4": {"native-h2c-packet-halves", "bank-a-read-address", "bank-a-read-return", "native-c2h-core",
           "native-c2h-bank-a", "codec-egress"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write(path, data):
    with path.open("x") as stream:
        stream.write(json.dumps(data, indent=2, sort_keys=True) + "\n")


def rows(path):
    with path.open() as stream:
        return list(DictReader(stream, delimiter="\t"))


def verify_sources(fit, route):
    prep = json.loads((fit / "preparation.json").read_text())
    base = prep["expected_base_id"]
    persona = int(route[1:])
    top = (fit / f"{PROJECT}.sv").read_text()
    persona_literal = f"assign running_persona_id = fit_reset_n ? 32'd{persona} : 32'd0;"
    require(re.fullmatch("[0-9a-f]{64}", base) and prep.get("boot_persona_id", persona) == persona and
            top.count(persona_literal) == 1, "the compiled top does not identify the selected camera persona")
    for relative, expected in prep["direct_files"].items():
        path = fit / relative
        actual = digest(path)
        if relative == f"{PROJECT}.qsf" and actual != expected:
            stable = (line for line in path.read_bytes().splitlines(keepends=True)
                      if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
            actual = sha256(b"".join(stable)).hexdigest()
        require(actual == expected, f"fitted source differs from the preparation manifest: {relative}")
    require(top.count(base) == 1, "compiled top does not contain the exact base ID")
    return base


def collect_global(fit, base):
    stem = fit / "output_files" / PROJECT
    files = {name: stem.with_suffix(ext) for name, ext in
             (("sof", ".sof"), ("fit_summary", ".fit.summary"), ("sta_summary", ".sta.summary"),
              ("sta_report", ".sta.rpt"), ("assembler_report", ".asm.rpt"))}
    fitter = files["fit_summary"].read_text()
    require(f"Device : {DEVICE}" in fitter and "Fitter Status : Successful" in fitter and
            "Quartus Prime Assembler was successful" in files["assembler_report"].read_text() and
            files["sof"].stat().st_size > 0, "the exact Arria 10 fit must have assembled successfully")
    checks = {name: [] for name in CHECKS}
    for kind, clock, slack, tns, corner in SUMMARY.findall(files["sta_summary"].read_text()):
        checks[kind].append({"clock": clock, "slack_ns": float(slack), "tns_ns": float(tns), "corner": corner.strip()})
    require(all(checks.values()), "STA summary is missing required timing checks")
    worst = {kind: min(entries, key=lambda entry: entry["slack_ns"]) for kind, entries in checks.items()}
    negative = {kind: [entry for entry in entries if entry["slack_ns"] < 0 or entry["tns_ns"] != 0]
                for kind, entries in checks.items()}
    return {"scope": "native Arria 10 routed image and timing summary", "device": DEVICE, "base_id": base,
            "preparation_sha256": digest(fit / "preparation.json"), "routed_timing_pass": not any(negative.values()),
            "hardware_run": False, "worst_by_check": worst, "negative_by_check": negative,
            **{f"{name}_sha256": digest(path) for name, path in files.items()}}


def timequest(executable, fit, script, log, *args):
    with log.open("xb") as out:
        subprocess.run([executable, "-t", script, PROJECT, *args], cwd=fit, stdout=out,
                       stderr=subprocess.STDOUT, check=True, timeout=360)


def hip_audit(executable, fit, output):
    assignments = CAPTURE.findall((fit / f"{PROJECT}.qsf").read_text())
    placements = {target: site for site, target in assignments}
    require(placements and len(placements) == len(assignments), "missing or duplicate P1 capture locations in the QSF")
    settings, reports = output / "hip-settings.tsv", output / "hip"
    settings.write_text("".join(f"location\t{name}\t{site}\n" for name, site in placements.items()))
    script = QUARTUS / "prores-av1-1080p-native-readback-verify-v4/timing/audit_p1_v4_hip.tcl"
    timequest(executable, fit, script, output / "p1-hip.log", settings, reports, str(len(placements)))
    helper = QUARTUS / "hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/verify_postfit.py"
    parse = run_path(str(helper))["parse"]
    coverage = {(corner, check) for corner in CORNERS for check in ("setup", "hold")}
    groups = {}
    for row in rows(reports / "captures.tsv"):
        capture = row["capture"]
        require(re.sub(r"~DUPLICATE\d*$", "", capture) == row["logical"] and row["logical"] in placements,
                f"unexpected direct HIP capture {capture}")
        report = reports / row["report"]
        require(report.parent == reports and report.suffix == ".rpt", "unexpected direct HIP report name")
        site, ports, slack = parse(report, row)
        groups.setdefault(capture, []).append({**row, "physical_site": site, "ports": ports, "minimum_ns": slack,
                                                "detail_sha256": digest(report)})
    require(placements.keys() <= groups.keys(), "a canonical P1 capture was not timed")
    for paths in groups.values():
        require(len(paths) == len(coverage) and {(row["corner"], row["check"]) for row in paths} == coverage,
                "incomplete direct HIP setup and hold coverage")
    bindings = {name: {row["physical_site"] for row in groups[name]} == {site} for name, site in placements.items()}
    failures = rows(reports / "failing.tsv")
    require(all((row["corner"], row["check"]) in coverage and float(row["slack_ns"]) < 0 for row in failures),
            "invalid direct HIP failure record")
    passed = all(bindings.values()) and not failures and all(
        row["minimum_ns"] >= 0 for group in groups.values() for row in group)
    return passed, {"pcie_capture_bindings": bindings, "hip_failures": failures, "hip_paths": groups}


def audit(route, fit, compile_log, output, executable):
    require("Quartus Prime Shell was successful" in compile_log.read_text(), "compile did not finish")
    base = verify_sources(fit, route)
    global_timing = collect_global(fit, base)
    output.mkdir()
    summary = output / "routed-timing.json"
    write(summary, global_timing)
    target = output / ("named-paths" if route == "p4" else "bank-a")
    if route == "p4":
        timequest(executable, fit, HERE / "p4-address/audit_p4_native.tcl", output / "p4-timequest.log", target)
    else:
        timequest(executable, fit, HERE.parent / "p1-native-replay/audit_p1_bar_write_id.tcl",
                  output / "p1-bank-a.log", target, "readback-stage")
    records = rows(target / "paths.tsv")
    actual = {(row["group"], row["corner"], row["check"]) for row in records}
    expected = {(group, corner, check) for group in GROUPS[route] for corner in CORNERS for check in ("setup", "hold")}
    require(actual == expected and len(records) == len(actual) and all(int(row["endpoint_count"]) > 0 for row in records),
            "named TimeQuest audit lacks complete four-corner setup and hold coverage")
    for row in records:
        report = target / row["report"]
        require(report.parent == target and report.suffix == ".rpt", "unexpected named path report name")
        row["detail_sha256"] = digest(report)
    minima = {group: min(float(row["slack_ns"]) for row in records if row["group"] == group)
              for group in sorted(GROUPS[route])}
    hip_pass, hip_detail = hip_audit(executable, fit, output) if route == "p1" else (True, {})
    require(verify_sources(fit, route) == base and collect_global(fit, base) == global_timing,
            "the fitted sources or output files changed during timing analysis")
    named = {"base_id": base, "sof_sha256": global_timing["sof_sha256"], "routed_summary_sha256": digest(summary),
             "routed_timing_pass": global_timing["routed_timing_pass"], "named_timing_pass": hip_pass and min(minima.values()) >= 0,
             "minimum_named_slack_ns": minima, "named_paths": records, "hardware_run": False, **hip_detail}
    write(output / "bound-audit.json", named)
    print(json.dumps({"base_id": base, "routed_timing_pass": named["routed_timing_pass"],
                      "named_timing_pass": named["named_timing_pass"], "minimum_named_slack_ns": minima}, indent=2))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=GROUPS)
    for argument in ("fit", "compile_log", "output"):
        parser.add_argument(argument, type=lambda value: Path(value).resolve())
    parser.add_argument("--quartus-sta", default="quartus_sta", help="executable in the same environment as Python")
    args = parser.parse_args()
    audit(args.route, args.fit, args.compile_log, args.output, args.quartus_sta)
