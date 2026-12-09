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
                     r"\{(pcie\|(?:link_up_sync|application\|rx_[^}]+|shared_rx_capture\.(?:data_q\[\d+\]|eop_q)))\}$")
OPTIMIZED_HIP_CAPTURE = re.compile(r"(?:pcie\|application\|rx_sample|payload_dma\|rx_sample_tlp)\[\d+\]")
SHARED_HIP_DATA = "pcie|shared_rx_capture.data_q"
SHARED_HIP_CAPTURE = re.compile(re.escape(SHARED_HIP_DATA) + r"\[(\d+)\]")
HIP_RX_ERROR = "pcie|application|rx_error_q"
HIP_RX_EOP = "pcie|application|rx_eop_q"
SHARED_HIP_EOP = "pcie|shared_rx_capture.eop_q"
HIP_OPTIMIZATION = "PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION"
HIP_CAPTURE_ALIAS = re.compile(r"~DUPLICATE(?:_?\d+)?$")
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


def hip_optimization(name):
    return f"set_instance_assignment -name {HIP_OPTIMIZATION} ON -to {{{name}}} -entity {PROJECT}"


def shared_hip_settings(lines, placements, evidence, requested):
    bits = evidence.get("previous_negative_data_bits")
    fixed = evidence.get("fixed_shared_data_sites")
    require(isinstance(bits, list) and len(bits) == 39 and all(type(bit) is int and 0 <= bit < 256 for bit in bits) and
            len(set(bits)) == len(bits) and isinstance(fixed, dict) and evidence.get("shared_data_optimized_bits") == 256,
            "invalid shared HIP capture evidence")
    shared_locations = {name: site for name, site in placements.items() if SHARED_HIP_CAPTURE.fullmatch(name)}
    require(fixed.keys() == shared_locations.keys(), "the sealed shared HIP sites do not match the fitted QSF")
    for target, site in shared_locations.items():
        bit = int(SHARED_HIP_CAPTURE.fullmatch(target)[1])
        record = fixed[target]
        required_site = f"set_location_assignment {site} -to {{{target}}}"
        location_prefix = f"set_location_assignment {site} -to "
        require(isinstance(record, dict) and record.get("site") == site and
                record.get("control_endpoint") == f"pcie|application|rx_sample[{bit}]" and
                isinstance(record.get("control_minimum_ns"), (int, float)) and record["control_minimum_ns"] > 0 and
                [line for line in lines if line.startswith(location_prefix)] == [required_site],
                f"shared HIP capture site is unbound or collides at {target}")
    require(set(requested) == {f"{SHARED_HIP_DATA}[{bit}]" for bit in bits} | shared_locations.keys() | {HIP_RX_ERROR},
            "shared HIP named capture inventory differs from the sealed target union")
    shared_eop = evidence.get("fixed_shared_eop")
    if shared_eop is None:
        require(SHARED_HIP_EOP not in placements, "a shared HIP EOP site requires sealed fit evidence")
    else:
        site = placements.get(SHARED_HIP_EOP)
        require(isinstance(shared_eop, dict) and site is not None and shared_eop.get("site") == site and
                shared_eop.get("control_endpoint") == HIP_RX_EOP and shared_eop.get("control_hard_port") == "rx_st_eop[0]" and
                isinstance(shared_eop.get("control_minimum_ns"), (int, float)) and shared_eop["control_minimum_ns"] > 0 and
                [line for line in lines if line.startswith(f"set_location_assignment {site} -to ")] ==
                [f"set_location_assignment {site} -to {{{SHARED_HIP_EOP}}}"] and
                lines.count(hip_optimization(SHARED_HIP_EOP)) == 1 and
                not any(f" -to {{{HIP_RX_EOP}}}" in line for line in lines),
                "the shared HIP EOP site, hint or previous capture assignment differs from the sealed transfer")
    for name in (f"{SHARED_HIP_DATA}[{bit}]" for bit in range(256)):
        require(lines.count(hip_optimization(name)) == 1, f"missing or duplicate HIP optimization for {name}")
    for line in lines:
        if line.startswith("set_location_assignment ") or line.startswith(f"set_instance_assignment -name {HIP_OPTIMIZATION} "):
            target = re.search(r" -to \{([^}]+)\}", line)
            require(not target or not OPTIMIZED_HIP_CAPTURE.fullmatch(target[1]),
                    "a retired per-consumer HIP data capture remains in the fitted QSF")


def hip_settings(fit):
    qsf = (fit / f"{PROJECT}.qsf").read_text()
    assignments = CAPTURE.findall(qsf)
    placements = {target: site for site, target in assignments}
    require(placements and len(placements) == len(assignments), "missing or duplicate P1 capture locations in the QSF")
    prep = json.loads((fit / "preparation.json").read_text())
    identity = prep.get("base_id_preimage", {})
    evidence = identity.get("hip_fit_evidence")
    if evidence is None:
        require(SHARED_HIP_EOP not in placements and not any(SHARED_HIP_CAPTURE.fullmatch(name) for name in placements),
                "a shared HIP capture site requires sealed fit evidence")
        return placements, []
    require(isinstance(evidence, dict), "invalid sealed P1 HIP capture evidence")
    profile = evidence.get("capture_profile")
    require(profile in (None, "shared-hip-rx"), "unknown P1 HIP capture profile")
    optimized = evidence.get("capture_targets")
    require(isinstance(optimized, list) and optimized and
            all(isinstance(name, str) for name in optimized) and
            len(optimized) == len(set(optimized)), "invalid sealed P1 HIP capture targets")
    stable = re.sub(r"(?m)^set_global_assignment -name LAST_QUARTUS_VERSION .*\n", "", qsf)
    qsf_sha = sha256(stable.encode()).hexdigest()
    preimage = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    require(sha256(preimage).hexdigest() == prep["expected_base_id"] and
            identity.get("fit_qsf_sha256") == evidence.get("fit_qsf_sha256") == qsf_sha and
            prep["direct_files"][f"{PROJECT}.qsf"] == qsf_sha,
            "sealed P1 HIP capture targets do not bind the fitted QSF")
    lines = stable.splitlines()
    if profile == "shared-hip-rx":
        shared_hip_settings(lines, placements, evidence, optimized)
    else:
        require(all(OPTIMIZED_HIP_CAPTURE.fullmatch(name) for name in optimized) and
                SHARED_HIP_EOP not in placements and not any(SHARED_HIP_CAPTURE.fullmatch(name) for name in placements),
                "invalid legacy P1 HIP targets")
    for name in optimized:
        require(lines.count(hip_optimization(name)) == 1, f"missing or duplicate sealed optimization for {name}")
    return placements, optimized


def hip_audit(executable, fit, output):
    placements, optimized = hip_settings(fit)
    requested = placements.keys() | set(optimized)
    settings, reports = output / "hip-settings.tsv", output / "hip"
    settings.write_text("".join(f"location\t{name}\t{site}\n" for name, site in placements.items()) +
                        "".join(f"optimized_capture\t{name}\tON\n" for name in optimized))
    script = QUARTUS / "prores-av1-1080p-native-readback-verify-v4/timing/audit_p1_v4_hip.tcl"
    timequest(executable, fit, script, output / "p1-hip.log", settings, reports, str(len(placements)))
    helper = QUARTUS / "hevc-av1-1080p-native-lease-address-v6-no-alias-regions/timing/verify_postfit.py"
    parse = run_path(str(helper))["parse"]
    coverage = {(corner, check) for corner in CORNERS for check in ("setup", "hold")}
    groups = {}
    for row in rows(reports / "captures.tsv"):
        capture = row["capture"]
        require(HIP_CAPTURE_ALIAS.sub("", capture) == row["logical"] and row["logical"] in requested,
                f"unexpected direct HIP capture {capture}")
        report = reports / row["report"]
        require(report.parent == reports and report.suffix == ".rpt", "unexpected direct HIP report name")
        site, ports, slack = parse(report, row)
        shared_data = SHARED_HIP_CAPTURE.fullmatch(row["logical"])
        if shared_data:
            require(ports == [f"rx_st_data[{shared_data[1]}]"], f"wrong physical HIP data bit for {capture}")
        if row["logical"] == SHARED_HIP_EOP:
            require(ports == ["rx_st_eop[0]"], f"wrong physical HIP EOP port for {capture}")
        groups.setdefault(capture, []).append({**row, "physical_site": site, "ports": ports, "minimum_ns": slack,
                                                "detail_sha256": digest(report)})
    require(placements.keys() <= groups.keys(), "a canonical P1 capture was not timed")
    for paths in groups.values():
        require(len(paths) == len(coverage) and {(row["corner"], row["check"]) for row in paths} == coverage,
                "incomplete direct HIP setup and hold coverage")
    bindings = {name: {row["physical_site"] for row in groups[name]} == {site} for name, site in placements.items()}
    optimized_bindings = {name: sorted(capture for capture in groups if HIP_CAPTURE_ALIAS.sub("", capture) == name)
                          for name in optimized}
    require(all(optimized_bindings.values()), "a sealed optimized P1 capture was not timed")
    failures = rows(reports / "failing.tsv")
    require(all((row["corner"], row["check"]) in coverage and float(row["slack_ns"]) < 0 for row in failures),
            "invalid direct HIP failure record")
    passed = all(bindings.values()) and not failures and all(
        row["minimum_ns"] >= 0 for group in groups.values() for row in group)
    result = {"pcie_capture_bindings": bindings, "hip_failures": failures, "hip_paths": groups}
    if optimized:
        result["pcie_optimized_capture_bindings"] = optimized_bindings
    shared_data_bindings = {name: captures == [name] for name, captures in optimized_bindings.items()
                            if SHARED_HIP_CAPTURE.fullmatch(name)}
    if shared_data_bindings:
        for capture, paths in groups.items():
            if SHARED_HIP_CAPTURE.fullmatch(HIP_CAPTURE_ALIAS.sub("", capture)):
                require(len({row["physical_site"] for row in paths}) == 1,
                        f"shared HIP physical site varies between corners for {capture}")
        result["pcie_shared_data_capture_bindings"] = shared_data_bindings
        passed &= all(shared_data_bindings.values())
    if SHARED_HIP_EOP in placements:
        captures = {name for name in groups if HIP_CAPTURE_ALIAS.sub("", name) == SHARED_HIP_EOP}
        result["pcie_shared_eop_capture_binding"] = captures == {SHARED_HIP_EOP} and bindings[SHARED_HIP_EOP]
        passed &= result["pcie_shared_eop_capture_binding"]
    return passed, result


def audit(route, fit, compile_log, output, executable, *, readback_operands=False, readback_byte_pipeline=False):
    require("Quartus Prime Shell was successful" in compile_log.read_text(), "compile did not finish")
    require(not (readback_operands and readback_byte_pipeline), "select one P1 readback audit profile")
    require(route == "p1" or not (readback_operands or readback_byte_pipeline), "Bank A readback staging is a P1 audit option")
    base = verify_sources(fit, route)
    global_timing = collect_global(fit, base)
    output.mkdir()
    summary = output / "routed-timing.json"
    write(summary, global_timing)
    target = output / ("named-paths" if route == "p4" else "bank-a")
    if route == "p4":
        timequest(executable, fit, HERE / "p4-address/audit_p4_native.tcl", output / "p4-timequest.log", target)
    else:
        if readback_byte_pipeline:
            mode = "readback-byte-pipeline"
        else:
            mode = "readback-operands" if readback_operands else "readback-stage"
        timequest(executable, fit, HERE.parent / "p1-native-replay/audit_p1_bar_write_id.tcl",
                  output / "p1-bank-a.log", target, mode)
    groups = set(GROUPS[route])
    if readback_operands or readback_byte_pipeline:
        groups.add("bank-a-readback-operands")
    if readback_byte_pipeline:
        groups.update(("bank-a-readback-byte", "bank-a-verify-tag", "bank-a-tag-to-operands"))
    records = rows(target / "paths.tsv")
    actual = {(row["group"], row["corner"], row["check"]) for row in records}
    expected = {(group, corner, check) for group in groups for corner in CORNERS for check in ("setup", "hold")}
    require(actual == expected and len(records) == len(actual) and all(int(row["endpoint_count"]) > 0 for row in records),
            "named TimeQuest audit lacks complete four-corner setup and hold coverage")
    for row in records:
        report = target / row["report"]
        require(report.parent == target and report.suffix == ".rpt", "unexpected named path report name")
        row["detail_sha256"] = digest(report)
    minima = {group: min(float(row["slack_ns"]) for row in records if row["group"] == group)
              for group in sorted(groups)}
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
    readback = parser.add_mutually_exclusive_group()
    readback.add_argument("--readback-operands", action="store_true", help="also audit the P1 comparator operand registers")
    readback.add_argument("--readback-byte-pipeline", action="store_true", help="audit the P1 registered tag and byte comparator")
    args = parser.parse_args()
    audit(args.route, args.fit, args.compile_log, args.output, args.quartus_sta,
          readback_operands=args.readback_operands, readback_byte_pipeline=args.readback_byte_pipeline)
