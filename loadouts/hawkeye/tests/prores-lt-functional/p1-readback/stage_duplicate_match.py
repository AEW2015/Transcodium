#!/usr/bin/env python3
"""Register the completed Bank A duplicate check before the write pool enable."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import shutil

from run import HAWKEYE, SOURCE, SUPPORT, TESTBENCH, digest, require, response_sequence, run_model
from stage import make_aw_directed, replace


HERE = Path(__file__).resolve().parent
CONTROL = "0989ad60b83c52e3cf95dba861475fa3e1e110a96803ed060aa24f6c1bd834b3"


def candidate(original):
    if sha256(original).hexdigest() != CONTROL:
        raise ValueError("expected the exact TX and B-response candidate EMIF batch adapter")
    source = replace(original.decode(), "    logic address_saved, address_match_valid, data_saved;",
                     "    logic address_saved, address_match_valid, duplicate_match_valid, data_saved;")
    source = replace(source, "    logic duplicate_address;", "    logic duplicate_match, duplicate_address;")
    source = replace(source, "    wire flush = count != 0 && (count == POOL_BITS'(DEPTH) || (&collect_wait) || duplicate_address);",
                     "    wire flush = count != 0 && (count == POOL_BITS'(DEPTH) || (&collect_wait) ||\n"
                     "                                (address_saved && duplicate_match_valid && duplicate_address));")
    source = replace(source, """        duplicate_address = 0;
        for (int slot = 0; slot < DEPTH; slot++)
            if (slot < int'(count) && touches_ddr[slot] && address_saved && address_match_valid && (&saved_address_match[slot]))
                duplicate_address = 1;""", """        duplicate_match = 0;
        for (int slot = 0; slot < DEPTH; slot++)
            if (slot < int'(count) && touches_ddr[slot] && (&saved_address_match[slot]))
                duplicate_match = 1;""")
    source = replace(source, "    always_ff @(posedge clk) begin\n        for (int slot = 0; slot < DEPTH; slot++) begin",
                     "    always_ff @(posedge clk) begin\n"
                     "        // Keep the pool-wide match reduction off the data-pool load enable.\n"
                     "        duplicate_address <= duplicate_match;\n"
                     "        for (int slot = 0; slot < DEPTH; slot++) begin")
    source = replace(source, "            address_match_valid <= 0;", "            address_match_valid <= 0;\n"
                     "            duplicate_match_valid <= 0;")
    source = replace(source, "            address_match_valid <= address_saved;",
                     "            address_match_valid <= address_saved;\n"
                     "            duplicate_match_valid <= address_saved && address_match_valid;")
    source = replace(source, "end else if (!flush && address_saved && address_match_valid && data_saved) begin",
                     "end else if (!flush && address_saved && duplicate_match_valid && data_saved) begin")
    return source.encode()


def run(project, work, tool):
    reference = project / SOURCE
    support = [project / path for path in SUPPORT]
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"](tool)
    work.mkdir()
    rtl = work / reference.name
    rtl.write_bytes(candidate(reference.read_bytes()))
    bench = work / TESTBENCH.name
    bench.write_text(make_aw_directed(TESTBENCH.read_text()))
    control, control_trace = run_model(tool, environment, work / "control", bench, reference, support)
    updated, updated_trace = run_model(tool, environment, work / "candidate", bench, rtl, support)
    profiles = []
    for width, mode in sorted(control):
        key = width, mode
        writes = response_sequence(updated_trace[key], 5, 2)
        reads = response_sequence(updated_trace[key], 4, 3)
        require(updated[key] == control[key], f"readback completion changed for {width}-bit mode {mode}")
        require(writes == response_sequence(control_trace[key], 5, 2) and
                reads == response_sequence(control_trace[key], 4, 3), f"response order changed on {width}-bit bridge")
        profiles.append({"native_width": width, "interleaved": bool(mode), "last_native_r_to_first_b_cycles": updated[key],
                         "ordered_b_responses": len(writes), "ordered_r_responses": len(reads)})
    for name in ("control", "candidate"):
        require((work / name / "run.log").read_text().count("AW_MATCH_PARKED_DESCRIPTOR_PASS") == len(profiles),
                f"{name} failed a pending same-address AW with late W during old pool retirement")
    return {"scope": "P1 Bank A registered duplicate reduction before write pool admission",
            "physical_hardware": False, "routed_timing_measured": False, "source_sha256": digest(reference),
            "candidate_sha256": digest(rtl), "testbench_sha256": digest(bench), "profiles": profiles}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="exact TX and B-response P1 model-project directory")
    parser.add_argument("output", type=Path, help="new scratch directory for both bridge models")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    report = run(args.project.resolve(), args.output.resolve(), tool)
    result = args.output / "result.json"
    result.write_text(json.dumps(report, indent=2) + "\n")
    if report != json.loads((HERE / "registered-duplicate-comparison.json").read_text()):
        raise ValueError("duplicate reduction differs from the checked regression")
    print(result)
