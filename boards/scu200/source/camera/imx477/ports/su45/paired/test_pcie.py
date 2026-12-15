#!/usr/bin/env python3
"""Test a staged cam6 PCIe requester and BAR using the SU65 protocol benches."""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import os
import re
import subprocess


SU65 = Path(__file__).resolve().parents[2] / "su65"


def once(text, expected, replacement):
    if text.count(expected) != 1:
        raise ValueError(f"Unexpected source for {expected!r}")
    return text.replace(expected, replacement)


def test(stage):
    src = stage / "platform"
    shell = (src / "stream_platform.sv").read_text()
    options = re.search(r"pcie_queued_codec_transport #\((.*?)\) user_application", shell, re.S)
    if not options:
        raise ValueError("Missing PCIe transport in platform")
    params = options[1]
    for field in (".CAPACITY_BEATS(131072)", ".INPUT_CAPACITY_BEATS(131072)",
                  ".INPUT_WIDTH(288)", ".RESULT_WIDTH(68)", ".INPUT_FOURCC(32'h366d6163)"):
        if params.count(field) != 1:
            raise ValueError(f"Expected {field} in platform")
    # Keep the bench's reduced-limit test by varying only the two capacities.
    params = params.replace("BEATS(131072)", "BEATS(LINES)")
    base = (SU65 / "transport/cam3_dma_tb.sv").read_text()
    base = base[:base.index("pcie_queued_codec_transport #(")] + (
        "pcie_queued_codec_transport #(" + params + base[base.index(") dut ("):])
    base = once(base, "32'h336d6163", "32'h366d6163")
    # A cam3 input command must fail without starting the new camera path.
    base = once(base, "32'h356d6163", "32'h336d6163")
    base = once(base, "logic [7:0] av1_data", "logic [67:0] av1_data")
    base = once(base, "av1_data = pixel(base+i);", "av1_data = {4'd1,56'd0,pixel(base+i)};")
    # The serial bench issues one command at a time. The prefetch scenario
    # exercises concurrent jobs using separate host source/destination pages.
    serial = once(base, "        submit(1,4,32,DST);\n        launch();\n        feed(0,32,0);",
                  "        launch();\n        feed(0,32,0);")
    serial = once(serial, "reap(0,67,0);", "reap(0,67,0);\n        submit(1,4,32,DST);")
    prefetch = base[:base.index("    initial begin\n        repeat (3) tick();")]
    prefetch = once(prefetch, "mmio(1,base+20,SRC[31:0]);", "mmio(1,base+20,SRC[31:0]+4096*(seq&1));")
    prefetch = once(prefetch, "mmio(0,20,seq+1);", "mmio(0,20,expected_tail);")
    prefetch += (SU65 / "fastdma/prefetch_test.svh").read_text()
    # Icarus cannot assign an unpacked array in one statement.
    bar = once((src / "queued_codec_bar.sv").read_text(), "cq[slot] <= cq_payload;",
               "for (int i=0; i<CQ_WORDS; i++) cq[slot][i] <= cq_payload[i];")
    root = os.environ.get("SCU200_IVERILOG_ROOT")
    compiler, runner = ["iverilog"], ["vvp"]
    if root:
        ivl = Path(root).resolve()
        lib = ivl / "lib/x86_64-linux-gnu/ivl"
        compiler = [ivl / "bin/iverilog", "-B", lib]
        runner = [ivl / "bin/vvp", "-M", lib]
    with TemporaryDirectory(prefix="cam6-pcie-") as folder:
        tmp = Path(folder)
        (tmp / "bar.sv").write_text(bar)
        for bench, lines in ((serial, 131072), (serial, 2), (prefetch, 131072)):
            (tmp / "test.sv").write_text(bench.replace("cam3", "cam6"))
            subprocess.run([*compiler, "-g2012", "-s", "cam6_dma_tb",
                            f"-Pcam6_dma_tb.LINES={lines}", "-o", "sim",
                            "bar.sv", "test.sv", src / "queued_codec_cq_cc.sv",
                            src / "pcie_queued_codec_transport.sv"], check=True, cwd=tmp)
            subprocess.run([*runner, "sim"], check=True, cwd=tmp)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, help="candidate from build-su45.sh stage")
    test(parser.parse_args().stage.resolve())
