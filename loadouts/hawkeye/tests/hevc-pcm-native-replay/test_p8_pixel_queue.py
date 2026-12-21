#!/usr/bin/env python3
"""Drive both exact P8 pixel FIFO boundaries with two clocks and backpressure."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

from stage_p8_pixel_queue import BUFFER, FIFO, PINS, PIXELS, STAGE, WRAPPER, candidate, checked_candidate
from stage_p8_read_token import BASE, digest


HERE = Path(__file__).resolve().parent
BENCH = HERE / "p8_pixel_queue_tb.sv"


def extract(source, beginning, name):
    rtl = source.decode()
    first = rtl.index(beginning)
    last = rtl.index("    avc_intra_pcm1080_pack4 encoder (", first)
    return f"""module {name} (
    input logic memory_clk, memory_rst, clk, codec_rst, pixel_ready, write_pixel, write_last,
    input logic [31:0] write_value,
    output wire write_ready, read_pixel,
    output wire [32:0] pixel_token
);
""" + rtl[first:last] + "endmodule\n"


def run(project, output, tool):
    source_inputs = {path: (project / path).read_bytes() for path in PINS}
    updated = candidate(source_inputs)
    output.mkdir(parents=True)
    boundaries = output / "pixel_queues.sv"
    boundaries.write_text(extract(source_inputs[WRAPPER], PIXELS, "p8_pixel_queue_direct") +
                          extract(updated, STAGE, "p8_pixel_queue_buffered"))
    environment = run_path(str(HERE.parent / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("x") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-Wno-TIMESCALEMOD", "-j", "1",
                        "--top-module", BENCH.stem, "--Mdir", obj, project / FIFO, project / BUFFER, boundaries, BENCH],
                       stdout=log, stderr=subprocess.STDOUT, env=environment, check=True, timeout=180)
    log = output / "run.log"
    with log.open("x") as stream:
        subprocess.run([obj / f"V{BENCH.stem}"], stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=30)
    matches = re.findall(r"^P8_PIXEL_QUEUE_PASS closed=496 failed_prefix=73 direct_reset=128 buffered_reset=130 held=(\d+)$",
                         log.read_text(), re.M)
    if len(matches) != 1:
        raise ValueError(f"the directed P8 pixel boundary test did not complete: {log}")
    proof = {"schema": 1, "scope": "P8 exact pixel FIFO boundary and C6-compatible elastic stage", "base_id": BASE,
             "physical_hardware": False, "parent_sources_sha256": PINS, "candidate_sha256": digest(updated),
             "testbench_sha256": digest(BENCH.read_bytes()), "driver_sha256": digest(Path(__file__).read_bytes()),
             "extracted_boundaries_sha256": digest(boundaries.read_bytes()), "modeled_clock_mhz": [200, 125],
             "exact_closed_frame_tokens": 496, "exact_failed_prefix_tokens": 73, "direct_reset_discard": 128,
             "candidate_reset_discard": 130, "held_output_cycles": int(matches[0])}
    result = output / "result.json"
    result.write_text(json.dumps(proof, indent=2) + "\n")
    checked_candidate(source_inputs, result)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="prepared P8 verify-response project")
    parser.add_argument("output", type=Path, help="fresh directed replay directory")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    print(run(args.project.resolve(), args.output.resolve(), tool))
