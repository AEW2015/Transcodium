#!/usr/bin/env python3
"""Check the original Sony AU0 cycle budget and differential CABAC bypass behavior."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_residual_bypass_feedback import AVC, ARITHMETIC, BRIDGE, HERE, candidate, change, controls


BENCH = HERE / "residual_bypass_feedback_tb.sv"
PROFILE = HERE / "sony-au0-context-handoff.json"
TARGET = 3_906_250
CLOCK = 125_000_000


def profile():
    prior = PROFILE.read_bytes()
    gap, = (row for row in json.loads(prior)["observations"] if row["gap_cycles"] == 3)
    slice_result = max(gap["slices"], key=lambda row: row["cycles_through_last_pixels"])
    vcl, = (i for i, row in enumerate(gap["profile_by_vcl"]) if row["first_mb"] == slice_result["first_mb"])
    counters = gap["profile_by_vcl"][vcl]
    context = gap["context_handoff_by_vcl"][vcl]
    cycles = slice_result["cycles_through_last_pixels"]
    residual = counters["entropy_phase_cycles"]["residual"]
    arithmetic = counters["arithmetic_phase_cycles"]
    commands = counters["arithmetic_commands"]
    count = sum(commands.values())
    bridge = counters["residual_bridge_phase_cycles"]
    residual_bins = counters["residual_arithmetic_commands"]
    bins = sum(residual_bins.values())
    bypasses = residual_bins["bypass"]
    renormalize = arithmetic["renormalize"]
    serial_floor = count + renormalize
    if cycles != 12_418_765 or context["cached_reads_held_for_command_ready"] != 0 or (
            sum(bridge.values()) != residual or bridge["context"] != residual_bins["decision"] or
            bridge["command"] != bypasses + context["cold_reads_registered"] or
            counters["waits"]["source_bit_wait_cycles"] != 0 or
            counters["waits"]["bypass_commands_with_available_bit"] != bypasses):
        raise ValueError("the profiled original VCL4 accounting no longer matches the sealed trace")
    return {"profile_sha256": sha256(prior).hexdigest(), "vcl_index_zero_based": vcl,
            "first_macroblock": slice_result["first_mb"], "gap_cycles": gap["gap_cycles"],
            "target_picture_cycles": TARGET, "slice_cycles": cycles, "residual_cycles": residual,
            "arithmetic_commands": commands, "arithmetic_command_total": count,
            "arithmetic_await_command_without_acceptance": arithmetic["await_command"] - count,
            "arithmetic_renormalize_cycles": renormalize,
            "arithmetic_serial_renorm_lower_bound_cycles": serial_floor,
            "arithmetic_serial_renorm_lower_bound_fps_ceiling": CLOCK / serial_floor,
            "arithmetic_serial_renorm_minimum_cycle_deficit": serial_floor - TARGET,
            "remaining_cycles_after_one_arithmetic_command_per_clock": TARGET - count,
            "residual_bridge_cycles": bridge, "residual_commands": residual_bins,
            "residual_bridge_idle_beyond_request_acceptance_cycles": bridge["idle"] - bins,
            "residual_bridge_response_beyond_retirement_cycles": bridge["response"] - bins,
            "cold_context_command_cycles": context["cold_reads_registered"], "source_bit_wait_cycles": 0,
            "direct_bypass_maximum_cycle_savings": bypasses,
            "direct_bypass_best_case_projected_slice_cycles": cycles - bypasses,
            "direct_bypass_best_case_projected_fps": CLOCK / (cycles - bypasses)}


def run(output, verilator):
    control_context, arithmetic = controls()
    model = candidate(control_context)
    table = AVC / "cabac/avc_cabac_tables.svh"
    output.mkdir()
    before, after, decoder = (output / name for name in ("avc_cabac_residual_context_control.sv", BRIDGE, ARITHMETIC))
    before.write_text(change(control_context.decode(), "module avc_cabac_residual_context (",
                             "module avc_cabac_residual_context_control ("))
    after.write_bytes(model)
    decoder.write_bytes(arithmetic)
    tools = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](verilator)
    obj = output / "obj"
    with (output / "build.log").open("xb") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "--Wall", "-Wno-TIMESCALEMOD", "-Wno-DECLFILENAME",
                        "-j", "1", "--top-module", BENCH.stem, "--Mdir", obj, f"-I{table.parent}",
                        before, after, decoder, BENCH], env=tools["verilator_environment"](tool), stdout=log,
                       stderr=subprocess.STDOUT, timeout=180, check=True)
    with (output / "run.log").open("xb") as log:
        subprocess.run([obj / f"V{BENCH.stem}"], stdout=log, stderr=subprocess.STDOUT, timeout=30, check=True)
    line, = re.findall(r"^RESIDUAL_BYPASS_PASS (.+)$", (output / "run.log").read_text(), re.M)
    receipt = {"scope": "sealed Sony AU0 VCL4 cycle accounting and directed residual bridge plus CABAC arithmetic comparison",
               "physical_hardware": False, "joined_original_slice_replay": False,
               "control_bridge_sha256": sha256(control_context).hexdigest(), "candidate_bridge_sha256": sha256(model).hexdigest(),
               "arithmetic_sha256": sha256(arithmetic).hexdigest(), "tables_sha256": sha256(table.read_bytes()).hexdigest(),
               "testbench_sha256": sha256(BENCH.read_bytes()).hexdigest(), "original_au0_profile": profile(),
               "directed": {name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.output, args.verilator)
