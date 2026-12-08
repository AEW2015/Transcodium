#!/usr/bin/env python3
"""Isolate a registered read-address cut on the routed P2 application source."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
MAILBOX_SHA = "225f476f73c63c479382154431dd81937152650ecd0db8abcce754003834471b"
SCATTER_SHA = "622c0e39ab44cadfc36f15ca90ae63bebdf54d8171f445b68c41e25d995a1e95"


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"unexpected mailbox source at {old}")
    return text.replace(old, new, 1)


def stage_read_address(source):
    source = replace(source, "    input  wire [31:0]   mailbox_readdata,",
        "    output wire [11:0]   mailbox_read_address,\n    input  wire [31:0]   mailbox_readdata,")
    source = replace(source, "    logic [31:0] completion_data;\n", """    logic [31:0] completion_data;
    logic read_pending;
    logic [11:0] read_address;
    logic [15:0] read_requester;
    logic [7:0] read_tag;
    assign mailbox_read_address = read_address;
""")
    source = replace(source, "    wire completion_issue = tx_ready && completion_offer;\n", """    wire completion_issue = tx_ready && completion_offer;
    wire read_response_take = read_pending && (!completion_pending || completion_issue);
""")
    source = replace(source, "            completion_data <= 0;\n", """            completion_data <= 0;
            read_pending <= 0;
            read_address <= 0;
            read_requester <= 0;
            read_tag <= 0;
""")
    source = replace(source, """            if (bar_read && (!completion_pending || completion_issue)) begin
                completion_pending <= 1'b1;
                completion_requester <= dw1[31:16];
                completion_tag <= dw1[15:8];
                completion_address <= offset[6:0];
                completion_data <= register_data(offset);
            end
""", """            if (read_response_take) begin
                completion_pending <= 1'b1;
                completion_requester <= read_requester;
                completion_tag <= read_tag;
                completion_address <= read_address[6:0];
                completion_data <= register_data(read_address);
            end
            if (!read_pending || read_response_take) begin
                read_pending <= bar_read;
                if (bar_read) begin
                    read_address <= offset;
                    read_requester <= dw1[31:16];
                    read_tag <= dw1[15:8];
                end
            end
""")
    return source


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path, help="prepared P2 Quartus project; only two pinned RTL leaves are read")
    cli.add_argument("output", type=Path, help="new test output directory")
    cli.add_argument("--iverilog", default="iverilog")
    cli.add_argument("--vvp", default="vvp")
    cli.add_argument("--iverilog-support", type=Path)
    args = cli.parse_args()
    donor = args.project / "hawkeye_native_dma_mailbox.sv"
    scatter = args.project / "rtl/support/native_sg_writer.sv"
    for path, expected in ((donor, MAILBOX_SHA), (scatter, SCATTER_SHA)):
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"pinned application input differs at {path.name}")
    source = donor.read_text()
    old = replace(source, "module hawkeye_native_dma_mailbox (", "module reference_mailbox (")
    candidate = stage_read_address(source)
    candidate = replace(candidate, "module hawkeye_native_dma_mailbox (", "module pipelined_mailbox (")
    args.output.mkdir()
    files = []
    for name, text in (("reference_mailbox.sv", old), ("pipelined_mailbox.sv", candidate)):
        target = args.output / name
        target.write_text(text)
        files.append(target)
        print(name, sha256(target.read_bytes()).hexdigest())
    executable = args.output / "directed.vvp"
    support = ["-B", str(args.iverilog_support)] if args.iverilog_support else []
    with (args.output / "compile.log").open("wb") as log:
        subprocess.run([args.iverilog, *support, "-g2012", "-DHAWKEYE_DMA_SG", "-s", "tb", "-o", executable,
                        *files, HERE / "tb.sv", scatter], check=True, stdout=log, stderr=subprocess.STDOUT)
    result = subprocess.run([args.vvp, executable], check=True, stdout=subprocess.PIPE, text=True)
    (args.output / "run.log").write_text(result.stdout)
    if "BAR_READ_STAGE_PASS reads=12 writes=2 invalid=7 extra_cycles_unstalled=1" not in result.stdout:
        raise ValueError("missing directed BAR read stage result")
    print(result.stdout, end="")


if __name__ == "__main__":
    main()
