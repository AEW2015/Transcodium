#!/usr/bin/env python3
"""Stage separate q116 HIP placement and Bank A native command captures."""

from argparse import ArgumentParser
from csv import DictReader
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess
from tempfile import TemporaryDirectory

from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_wide_av1 import DECKS, PROJECT, QSF, canonical, paired_sources, sha, write_profile


BASE = "621c67ccfed57c78f8ec9c936545ea3fccb948be17cf22ba3fddd64aa17b93dd"
SOURCE = "prepared/emif/hawkeye_pr_read_buffer.sv"
EMIF = "prepared/emif/hawkeye_codec_emif.sv"
TESTS = HAWKEYE / "tests/prores-lt-functional"
BENCH = TESTS / "p4-address/native_command_capture_tb.sv"
AUDIT_HASH = "25732c5d45b3c52b393252afb273b769c3736480ce61b87b399bb4d3fc21319a"
PLACEMENT = "PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION"
HIP_CLOCK = "pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg"
DUPLICATE = re.compile(r"~DUPLICATE(?:_?[0-9]+)?$")
FABRIC_CAPTURE = re.compile(r"(?:pcie\|application\|rx_sample|payload_dma\|rx_sample_tlp)\[[0-9]+\]")


def campaign(root):
    control = root / "combined"
    parent, preparation, verify = paired_sources(control)
    profile = json.loads((control / "profile.json").read_text())
    identity = profile["source_identity"]
    if (parent != BASE or profile["base_id"] != BASE or sha(canonical(identity)) != BASE or
            {name: sha((control / name / "preparation.json").read_bytes()) for name in DECKS} != profile["preparation_sha256"]):
        raise ValueError("expected the exact paired q116 combined fit and model")
    signoff = root / "signoff/p1"
    named_raw = (signoff / "bound-audit.json").read_bytes()
    if sha(named_raw) != AUDIT_HASH:
        raise ValueError("expected the exact combined q116 named timing audit")
    named = json.loads(named_raw)
    timing = (signoff / "routed-timing.json").read_bytes()
    if named["base_id"] != BASE or named["routed_summary_sha256"] != sha(timing):
        raise ValueError("the q116 timing reports do not describe the same base")
    return control, preparation, verify, identity, signoff, named, json.loads(timing)


def command_sources(control):
    model = control / "model-project"
    old = {name: (model / name).read_text() for name in (SOURCE, EMIF)}
    buffer = replace(old[SOURCE], "    parameter bit PARITY_STORAGE = 1'b0\n",
                     "    parameter bit PARITY_STORAGE = 1'b0,\n    parameter bit CAPTURE_IDLE_DATA = 1'b0\n")
    buffer = replace(buffer, """            if (push && !write_bank) head <= input_payload;
            if (push && write_bank) spare <= input_payload;""", """            // A free bank can sample privately. Push still publishes it.
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && !write_bank) head <= input_payload;
            if ((CAPTURE_IDLE_DATA ? occupied < 2 : push) && write_bank) spare <= input_payload;""")
    emif = replace(old[EMIF], "hawkeye_pr_read_buffer #(.WIDTH(321)) a_native_commands (",
                   "hawkeye_pr_read_buffer #(.WIDTH(321), .PARITY_STORAGE(1'b1), .CAPTURE_IDLE_DATA(1'b1)) a_native_commands (")
    return old, {SOURCE: buffer.encode(), EMIF: emif.encode()}


def reset_path(control, timing):
    report = (control / "fit-project/output_files" / f"{PROJECT}.sta.rpt").read_bytes()
    if sha(report) != timing["sta_report_sha256"]:
        raise ValueError("the q116 detailed timing report differs from the routed receipt")
    rows = [tuple(col.strip() for col in line.strip(';').split(';')) for line in report.decode().splitlines()
            if line.startswith("; -0.240 ;") and "ddr|a_native_commands|head[200]" in line]
    if len(rows) != 1:
        raise ValueError("expected one exact q116 native command setup failure")
    slack, launch, capture, *_ = rows[0]
    if not launch.endswith("|reset_sync_pri_sdc_anchor") or capture != "ddr|a_native_commands|head[200]":
        raise ValueError("the measured native command capture anchor differs")
    return {"sta_report_sha256": sha(report), "setup_slack_ns": float(slack), "launch": launch, "capture": capture}


def compare_command(root, output, verilator):
    control, _, _, _, _, _, timing = campaign(root)
    old, changes = command_sources(control)
    observed = reset_path(control, timing)
    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    executable = tools["resolve_tool"](verilator)
    output.mkdir()
    baseline, candidate = output / "control.sv", output / "candidate.sv"
    baseline.write_text(replace(old[SOURCE], "module hawkeye_pr_read_buffer #(", "module hawkeye_pr_read_buffer_control #("))
    candidate.write_bytes(changes[SOURCE])
    obj = output / "obj"
    with (output / "build.log").open("wb") as log:
        subprocess.run([executable, "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal", "--top-module",
                        BENCH.stem, "--Mdir", obj, baseline, candidate, BENCH],
                       env=tools["verilator_environment"](executable), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=180)
    with (output / "run.log").open("wb") as log:
        subprocess.run([obj / f"V{BENCH.stem}"], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=30)
    line, = re.findall(r"^NATIVE_COMMAND_CAPTURE_PASS (.+)$", (output / "run.log").read_text(), re.M)
    proof = {"scope": "exact q116 Bank A command queue cycle-equivalence with reset and stalls",
             "base_id": BASE, "physical_hardware": False, "width_bits": 321,
             "reference_path": observed, "testbench_sha256": sha(BENCH.read_bytes()),
             "parent_rtl_sha256": {name: sha(data.encode()) for name, data in old.items()},
             "candidate_rtl_sha256": {name: sha(data) for name, data in changes.items()},
             "checks": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(output / "result.json")


def hip_overlay(control, signoff, named):
    failing = signoff / "hip/failing.tsv"
    with failing.open() as stream:
        rows = list(DictReader(stream, delimiter="\t"))
    if rows != named["hip_failures"] or not any(row["target"] == "pcie|application|rx_sample[153]" and
                                                row["slack_ns"] == "-0.278" for row in rows):
        raise ValueError("expected the full reported q116 HIP failing path list")
    targets, generated = set(), set()
    for row in rows:
        if row["source"] != HIP_CLOCK or row["check"] != "setup" or float(row["slack_ns"]) >= 0:
            raise ValueError("the q116 retune only admits observed HIP setup failures")
        target = DUPLICATE.sub("", row["target"])
        (targets if FABRIC_CAPTURE.fullmatch(target) else generated).add(target)
    original = re.sub(r"(?m)^set_global_assignment -name LAST_QUARTUS_VERSION .*\n", "",
                      (control / "fit-project" / QSF).read_text())
    locations = re.findall(r"(?m)^set_location_assignment (FF_X\d+_Y\d+_N\d+) -to \{([^}]+)\}$", original)
    released = {name: site for site, name in locations if name in targets}
    if released != {"pcie|application|rx_sample[105]": "FF_X11_Y19_N7"}:
        raise ValueError("an unexpected fixed q116 HIP capture conflicts with the measured retune")
    qsf = original
    for name, site in released.items():
        qsf = replace(qsf, f"set_location_assignment {site} -to {{{name}}}\n", "")
    assignments = [f"set_instance_assignment -name {PLACEMENT} ON -to {{{name}}} -entity {PROJECT}"
                   for name in sorted(targets)]
    new = [assignment for assignment in assignments if assignment not in original.splitlines()]
    qsf += "\n# Direct fabric capture failures measured in the combined q116 fit.\n" + "\n".join(new) + "\n"
    evidence = {"failing_tsv_sha256": sha(failing.read_bytes()), "named_audit_sha256": AUDIT_HASH,
                "worst_measured_setup_ns": min(float(row["slack_ns"]) for row in rows),
                "capture_targets": sorted(targets), "new_assignments": len(new), "released_failing_fixed_sites": released,
                "remaining_generated_hip_targets": sorted(generated), "fit_qsf_sha256": sha(qsf.encode())}
    return qsf.encode(), evidence


def checked_command(control, timing, receipt):
    old, changes = command_sources(control)
    proof = json.loads(receipt.read_text())
    if (proof["base_id"] != BASE or proof["reference_path"] != reset_path(control, timing) or
            proof["testbench_sha256"] != sha(BENCH.read_bytes()) or
            proof["parent_rtl_sha256"] != {name: sha(data.encode()) for name, data in old.items()} or
            proof["candidate_rtl_sha256"] != {name: sha(data) for name, data in changes.items()} or
            proof["checks"]["pops"] < 1000 or proof["checks"]["flushes"] < 10):
        raise ValueError("the q116 command test does not bind the staged changes")
    evidence = {"directed_test_sha256": sha(receipt.read_bytes()), "reference_path": proof["reference_path"],
                "changed_rtl_sha256": proof["candidate_rtl_sha256"]}
    return changes, evidence


def stage(root, output, receipt=None):
    control, preparation, verify, identity, signoff, named, timing = campaign(root)
    qsf = None
    if receipt is None:
        changes = {}
        qsf, evidence = hip_overlay(control, signoff, named)
        scope = "P1 q116 measured HIP fabric capture retune"
    else:
        changes, evidence = checked_command(control, timing, receipt)
        scope = "P1 q116 native command parity and private capture"

    source_identity = {**identity, "parent": BASE, "scope": scope, "physical_transport_cut": evidence,
                       "rtl_changes_sha256": {**identity["rtl_changes_sha256"], **{name: sha(data) for name, data in changes.items()}}}
    if qsf is not None:
        source_identity["fit_qsf_sha256"] = sha(qsf)
    linux = control / "linux-module"
    host = {name: (linux / name).read_bytes() for name in identity["linux_source_sha256"]}
    spec = identity["firmware"]
    firmware = (linux / spec["name"]).read_bytes()
    if ({name: sha(data) for name, data in host.items()} != identity["linux_source_sha256"] or
            sha(firmware) != spec["sha256"] or len(firmware) != spec["bytes"]):
        raise ValueError("the q116 Linux paired source or firmware differs")
    with TemporaryDirectory(prefix="q116-physical-transport-", dir=output.parent) as scratch:
        candidate = Path(scratch) / "staged"
        profile = write_profile(control, candidate, preparation, verify, source_identity, changes, host, firmware,
                                fit_qsf=qsf)
        if any(verify(candidate / name, "p1") != profile["base_id"] for name in DECKS):
            raise ValueError("the staged q116 replay and fit source manifests disagree")
        result = {"scope": scope, "base_id": profile["base_id"], "parent_base_id": BASE, "physical_hardware": False,
                  "routed_timing_verified": False, "preparation_sha256": profile["preparation_sha256"], **evidence}
        (candidate / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        if output.exists():
            raise ValueError("the q116 staging output must be new")
        candidate.rename(output)
    print(profile["base_id"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    test = commands.add_parser("compare-command")
    command = commands.add_parser("stage-command")
    hip = commands.add_parser("stage-hip")
    for entry in (test, command, hip):
        entry.add_argument("campaign", type=lambda value: Path(value).resolve())
        entry.add_argument("output", type=lambda value: Path(value).resolve())
    test.add_argument("--verilator", default="verilator")
    command.add_argument("receipt", type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.action == "compare-command":
        compare_command(args.campaign, args.output, args.verilator)
    else:
        stage(args.campaign, args.output, getattr(args, "receipt", None))
