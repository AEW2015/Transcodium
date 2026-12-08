#!/usr/bin/env python3
"""Verify ordered and gated BAR replay on the staged P1 register cut."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess

from run_tx_priority import verify
from stage_tx_priority import HERE, MAILBOX, digest


def run(project, output, compiler, simulator, support):
    output.mkdir()
    testbench = HERE / "bar_stage_tb.sv"
    mailbox = verify(project, MAILBOX)
    sg = verify(project, "rtl/support/native_sg_writer.sv")
    executable = output / "bar-stage.vvp"
    command = [compiler]
    if support is not None:
        command += ["-B", support]
    command += ["-g2012", "-DHAWKEYE_DMA_SG", "-s", "bar_stage_tb", "-o", executable, testbench, mailbox, sg]
    with (output / "compile.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=65)
    log = subprocess.check_output([simulator, executable], stderr=subprocess.STDOUT, timeout=45)
    (output / "run.log").write_bytes(log)
    expected = b"P1_BAR_STAGE_PASS writes=1 completions=3 link_and_config_drops=2"
    if log.splitlines().count(expected) != 1:
        raise ValueError("ordered BAR read, write, or link and configuration drop check failed")
    result = {"scope": "P1 registered BAR command RTL with consecutive posted write and read plus link and config drops",
              "physical_hardware": False, "candidate_mailbox_sha256": digest(mailbox.read_bytes()),
              "testbench_sha256": digest(testbench.read_bytes()), "accepted_writes": 1, "exact_completions": 3,
              "suppressed_writes": 2}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(expected.decode())


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--iverilog-support", type=Path)
    args = parser.parse_args()
    run(args.project, args.output, args.iverilog, args.vvp, args.iverilog_support)
