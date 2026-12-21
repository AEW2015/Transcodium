#!/usr/bin/env python3
"""Compare the exact P1 V6 EMIF batch adapter with the readback stage."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
STAGING = runpy.run_path(str(HERE / "stage.py"))
make_candidate = STAGING["make_candidate"]
make_directed = STAGING["make_directed"]
HAWKEYE = HERE.parents[2]
QUARTUS = HAWKEYE / "quartus"
RECIPE = QUARTUS / "prores-av1-1080p-native-write-range-v6"
TESTBENCH = HAWKEYE / "transcoder/shell/hawkeye_emif_batch_tb.sv"
EXPECTED = HERE / "comparison.json"
EMIF = "prepared/emif"
SOURCE = f"{EMIF}/hawkeye_emif_batch.sv"
SUPPORT = tuple(f"{EMIF}/hawkeye_emif_{module}.sv" for module in ("bridge", "read_window", "command_mux"))
FULL = re.compile(r"READBACK_FULL_RATE width=(256|512) interleaved=([01]) consecutive=8 alternating_errors=4 first_b_after_last_r=(\d+)")
TRACE = re.compile(r"VERIFY_TRACE width=(256|512) interleaved=([01]) cycle=(\d+) state=([01]{8}) status=([01]{9}) read=([a-f0-9]+) write=([a-f0-9]+)")
PROFILES = {(256, 0), (256, 1), (512, 0), (512, 1)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def run_model(tool, environment, output, bench, source, support, *, build_jobs=2):
    output.mkdir()
    obj = output / "obj"
    with (output / "compile.log").open("wb") as stream:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", str(build_jobs), "-Wno-fatal", "-DHAWKEYE_EMIF_VERIFY_TRACE",
                        "--top-module", "hawkeye_emif_batch_tb", "--Mdir", obj, *support, source, bench],
                       cwd=output, env=environment, stdout=stream, stderr=subprocess.STDOUT, timeout=180, check=True)
    trace = subprocess.check_output([obj / "Vhawkeye_emif_batch_tb"], text=True, timeout=30)
    (output / "run.log").write_text(trace)
    observations = {}
    for width, mode, delay in FULL.findall(trace):
        observations[int(width), int(mode)] = int(delay)
    require(set(observations) == PROFILES and trace.count("HAWKEYE_EMIF_BATCH_PASS") == 4,
            "the run did not verify all four profiles")
    detailed = {profile: [] for profile in PROFILES}
    for width, mode, *signals in TRACE.findall(trace):
        detailed[int(width), int(mode)].append(signals)
    require(all(detailed.values()), "missing cycle-level interface traces")
    return observations, detailed


def response_sequence(trace, valid_bit, payload_pos):
    result = []
    previous = None
    for row in trace:
        payload = row[payload_pos] if row[1][valid_bit] == "1" else None
        if payload is not None and payload != previous:
            result.append(payload)
        previous = payload
    return result


def run(tool, work):
    preparation = runpy.run_path(str(QUARTUS / "prepare.py"))
    manifest = RECIPE / "manifest.json"
    p1 = json.loads(manifest.read_text())
    common = preparation["RECIPE"] / "manifest.json"
    preparation["checked_file"](common, p1["base_manifest_sha256"])
    sources = preparation["checked_sources"](RECIPE, p1, json.loads(common.read_text()))
    reference = sources[SOURCE]
    support = [sources[name] for name in SUPPORT]
    verilator_environment = runpy.run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    environment = verilator_environment(tool)
    work.mkdir(parents=True)
    candidate = work / reference.name
    candidate.write_text(make_candidate(reference.read_bytes()))
    bench = work / TESTBENCH.name
    bench.write_text(make_directed(TESTBENCH.read_text()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(run_model, tool, environment, work / "control", bench, reference, support)
        b = pool.submit(run_model, tool, environment, work / "candidate", bench, candidate, support)
        control, old_trace = a.result()
        staged, new_trace = b.result()
    profiles = []
    for width, mode in sorted(PROFILES):
        key = width, mode
        old, new = old_trace[key], new_trace[key]
        if not mode:
            require(old == new, f"separated {width}-bit interface changed cycle-by-cycle")
        require(staged[key] - control[key] == mode, f"wrong extra write fence cycle for {width}-bit mode {mode}")
        writes = response_sequence(new, 5, 2)
        reads = response_sequence(new, 4, 3)
        require(writes == response_sequence(old, 5, 2) and reads == response_sequence(old, 4, 3),
                f"AXI response values or order changed for {width}-bit mode {mode}")
        profiles.append({"memory_width": width, "interleaved": bool(mode), "consecutive_readback_responses": 8,
                         "alternating_corrupt_responses": 4, "b_responses_exact": len(writes), "r_responses_exact": len(reads),
                         "control_last_native_r_to_first_b_cycles": control[key],
                         "candidate_last_native_r_to_first_b_cycles": staged[key],
                         "separated_cycle_trace_identical": old == new if not mode else None})
    return {"scope": "isolated P1 V6 EMIF batch RTL simulation with the existing command mux and Avalon controller model",
            "physical_hardware": False, "routed_timing_measured": False, "p1_control_base_id": p1["base_id"],
            "p1_source_manifest_sha256": digest(manifest), "control_batch_sha256": digest(reference),
            "emif_support_sha256": {path.name: digest(path) for path in support},
            "candidate_batch_sha256": digest(candidate), "original_testbench_sha256": digest(TESTBENCH),
            "directed_testbench_sha256": digest(bench), "profiles": profiles}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    tool = Path(shutil.which(args.verilator) or args.verilator).resolve(strict=True)
    report = run(tool, args.work.resolve())
    result = args.work / EXPECTED.name
    result.write_text(json.dumps(report, indent=2) + "\n")
    if report != json.loads(EXPECTED.read_text()):
        raise SystemExit("comparison differs from the checked receipt")
    print(result)
