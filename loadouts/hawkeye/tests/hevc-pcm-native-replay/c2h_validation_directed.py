#!/usr/bin/env python3
"""Check P8 four-beat DMA payload, marker, fences and faults for both sources."""
from argparse import ArgumentParser
import json
from pathlib import Path
import re

from replay import RECIPES, check_project, checked, digest, helper, require


HERE = Path(__file__).resolve().parent
TOP = "pcm_c2h_duplex_tb"
TB = "74d4ef9e22fe924f29280845a4c9247e8f7f9d0a2b162f86ad29a692fcf7039a"
DEPS = ("hawkeye_mem_pkg.sv", "hawkeye_frame_pkg.sv", "native_stream_async_fifo.sv",
        "hawkeye_c2h_burst_read_cdc.sv", "hawkeye_dma_c2h_top.sv", "hawkeye_dma_c2h.sv")
VARIANTS = ("ar-lookahead", "band-base-c2h-validation")


def run(control, candidate, output, verilator):
    tool = helper.resolve_tool(verilator)
    tb = checked(HERE / "rtl/pcm_c2h_validation_tb.sv", TB)
    output.mkdir()
    results = {}
    for variant, project in zip(VARIANTS, (control, candidate), strict=True):
        files, recipe = check_project(project, RECIPES, "avc", variant)
        deps = []
        for name in DEPS:
            sources = [file for file in files if Path(file).name == name]
            require(len(sources) == 1, f"expected one pinned {name} in {variant}")
            deps.extend(sources)
        work = output / variant
        work.mkdir()
        command = [str(tool), "--binary", "--timing", "--assert", "-j", "1", "-Wno-fatal",
                   "--top-module", TOP, "--Mdir", str(work / "obj"), *deps, str(tb)]
        helper.run_logged(command, work, work / "compile.log", helper.verilator_environment(tool))
        log = work / "run.log"
        helper.run_logged([str(work / "obj" / f"V{TOP}")], work, log)
        transcript = log.read_text()
        helper.one_match(r"^HAWKEYE_PCM_DUPLEX_C2H_PASS$", transcript)
        checked_slots = [(int(slot), int(size), int(bursts), float(delay)) for slot, size, bursts, delay in re.findall(
            r"^PCM C2H slot=(\d+) bytes=(\d+) bursts=(\d+) marker_ns=([\d.]+)$", transcript, re.M)]
        require([entry[:3] for entry in checked_slots] == [(0, 3149811, 24608), (1, 3149811, 24608)],
                "C2H payload size, burst count or lease parity changed")
        require(re.findall(r"^C2H_FAULT_PASS kind=(\d+)$", transcript, re.M) == ["0", "1", "2", "3"],
                "C2H span, status, ID or last-beat regression failed")
        results[variant] = {"recipe_sha256": recipe, "c2h_rtl_sha256": digest(Path(deps[-1])),
                            "slot_byte_burst_and_marker_counts": checked_slots, "transcript_sha256": digest(log)}
    result = {"two_parities_byte_exact": True, "faults_passed": ["short span", "bad RRESP", "bad RID", "premature RLAST"],
              "testbench_sha256": TB, "variants": results}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("ar_control", type=Path)
    parser.add_argument("band_base_c2h_project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.ar_control.resolve(), args.band_base_c2h_project.resolve(), args.output.resolve(), args.verilator)
