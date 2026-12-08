#!/usr/bin/env python3
"""Compare P1 transmit issue and packet cycles using the P2 directed stimuli."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess

from stage_tx_priority import DONOR, MAILBOX, TX, digest, replace


def verify(project, name):
    staged = json.loads((project / "preparation.json").read_text())["direct_files"]
    source = project / name
    if digest(source.read_bytes()) != staged[Path(name).as_posix()]:
        raise ValueError(f"staged source changed: {name}")
    return source


def run(control, candidate, output, ivl, vvp, support):
    output.mkdir()
    control_tx = replace(verify(control, TX).read_text(), "module hawkeye_dma_native_tx (", "module reference_tx (")
    control_mailbox = replace(verify(control, MAILBOX).read_text(), "module hawkeye_native_dma_mailbox (",
                              "module reference_mailbox (")
    (output / "reference_tx.sv").write_text(control_tx)
    (output / "reference_mailbox.sv").write_text(control_mailbox)
    bench = (DONOR / "directed/tx_link_offer_tb.sv").read_text()
    bench = replace(bench, "hawkeye_native_dma_mailbox v4_mailbox (", "reference_mailbox v4_mailbox (")
    bench = replace(bench, ".tx_data_start(reference_start_offer), ", "")
    bench = replace(bench, ".legacy_data_start(reference_start_offer), ", "")
    bench = replace(bench, ".h2c_data_offer, .h2c_tlp, .h2c_issue(ref_h2c_issue)", ".h2c_tlp, .h2c_issue(ref_h2c_issue)")
    bench = replace(bench, ".c2h_empty, .c2h_data_offer, .c2h_tlp, .c2h_issue(ref_c2h_issue)",
                    ".c2h_empty, .c2h_tlp, .c2h_issue(ref_c2h_issue)")
    bench = replace(bench, "h2c_data_offer = config_valid && bus_master && 1'($urandom);\n"
                    "            c2h_data_offer = config_valid && bus_master && 1'($urandom);",
                    "requester_id = cycle % 23 < 3 ? 16'h1418 : 16'h1410;\n"
                    "            h2c_data_offer = config_valid && bus_master && requester_id == 16'h1410 && 1'($urandom);\n"
                    "            c2h_data_offer = config_valid && bus_master && requester_id == 16'h1410 && 1'($urandom);")
    (output / "tx_link_offer_tb.sv").write_text(bench)

    command = [ivl]
    if support is not None:
        command += ["-B", support]
    executable = output / "tx.vvp"
    sg = "rtl/support/native_sg_writer.sv"
    sg_path = verify(candidate, sg)
    if sg_path.read_bytes() != verify(control, sg).read_bytes():
        raise ValueError("the scatter-gather writer must match in both test lanes")
    command += ["-g2012", "-DHAWKEYE_DMA_SG", "-s", "tx_link_offer_tb", "-o", executable,
                output / "tx_link_offer_tb.sv", output / "reference_tx.sv", output / "reference_mailbox.sv",
                verify(candidate, TX), verify(candidate, MAILBOX), sg_path]
    with (output / "compile.log").open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=65)
    log = subprocess.check_output([vvp, executable], stderr=subprocess.STDOUT, timeout=45)
    (output / "run.log").write_bytes(log)
    line, = (line for line in log.decode().splitlines() if line.startswith("P2_TX_LINK_EQ cycles=12265 "))
    receipt = {"scope": "P1 old and new PCIe arbiter cycle equivalence under the P2 directed stimuli and requester changes",
               "candidate_tx_sha256": digest((candidate / TX).read_bytes()),
               "candidate_mailbox_sha256": digest((candidate / MAILBOX).read_bytes()),
               "testbench_sha256": digest(bench.encode()),
               "log_sha256": digest(log),
               "matched": dict(re.findall(r"(\w+)=([\d/]+)", line))}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(line)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for argument in ("control", "candidate", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--vvp", default="vvp")
    parser.add_argument("--iverilog-support", type=Path)
    args = parser.parse_args()
    run(args.control, args.candidate, args.output, args.iverilog, args.vvp, args.iverilog_support)
