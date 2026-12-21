#!/usr/bin/env python3
"""Exercise the tagged Sony chroma reconstruction crossing at 150 and 125 MHz."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[4]
FIFO = HAWKEYE / "quartus/prores-hevc-1080p/pcm-rtl/native_stream_async_fifo.sv"
FIFO_SHA = "f5c13940d178fc9e2124dd35efb27c91480c8931fdd96efd1bc736e45fe56910"
COMBINED = HERE.parent / "luma8_sign_first/sony-au0-luma8-sign-first-cbf-vcl4.json"
COMBINED_SHA = "001ac179b311a487e537c778e4e3d354e99be523241fcd388a32cef30e47a425"
TOP = "sony_recon_cdc_tb"
CLOCKS = {"entropy": 150_000_000, "reconstruction": 125_000_000}
PROFILES = ((0x3CE1, 151_397), (0x9A70, 2_456_831), (0x8C02, 5_694_447))
CASE_NAMES = ("sparse", "burst", "late_fault_pulse", "same_edge_commit_fault", "stale_token", "recovery_after_reset")
COUNTERS = (
    "sent", "macroblock_admissions", "coefficient_blocks", "stale_tokens_rejected", "drains",
    "exposed_recon_cycles", "hidden_recon_cycles", "fifo_full_producer_cycles", "peak_pending",
    "held_admission_cycles", "held_coefficient_cycles", "held_receipt_cycles", "reverse_receipt_visibility_fs",
)


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def verify(output, seed, phase, control):
    records = [line.split()[1:] for line in output.splitlines() if line.startswith("RECON_CDC ")]
    if [int(record[0]) for record in records] != list(range(len(CASE_NAMES))):
        raise ValueError("missing or unordered reconstruction crossing cases")
    stamp, = [line.split()[1:] for line in output.splitlines() if line.startswith("RECON_CDC_PASS ")]
    returned_seed, returned_phase, cancelled = map(int, stamp)
    if (returned_seed, returned_phase, cancelled) != (seed, phase, 2):
        raise ValueError("clock phase, seed or in-flight reset evidence differs")
    cases = {
        name: dict(zip(COUNTERS, map(int, record[1:]), strict=True))
        for name, record in zip(CASE_NAMES, records, strict=True)
    }
    burst = cases["burst"]
    if (burst["macroblock_admissions"], burst["coefficient_blocks"]) != (
        control["matching_macroblocks"], control["queue"]["retired_blocks"]
    ):
        raise ValueError("burst fixture does not cover the original VCL4 transaction counts")
    for case in cases.values():
        if case["macroblock_admissions"] + case["coefficient_blocks"] + case["stale_tokens_rejected"] + case["drains"] != case["sent"]:
            raise ValueError("forward transport accounting does not balance")
        case["exposed_recon_cycles_per_forward_token"] = case["exposed_recon_cycles"] / case["sent"]
    return {"seed": seed, "phase_fs": phase, "reset_discarded_inflight_tokens": cancelled, "cases": cases}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if digest(FIFO) != FIFO_SHA or digest(COMBINED) != COMBINED_SHA:
        raise SystemExit("the sealed FIFO source or combined Sony control receipt differs")
    control = json.loads(COMBINED.read_bytes())
    tool = Path(shutil.which(args.verilator) or args.verilator).absolute()
    environment = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    sources = (FIFO, HERE / "avc_sony_recon_cdc.sv", HERE / f"{TOP}.sv")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    build_log = work / "build.log"
    with build_log.open("w") as stream:
        build = subprocess.run([
            "/usr/bin/time", "-f", "%M %e", "-o", work / "build-resources.txt",
            tool, "--binary", "--timing", "--assert", "--Wall", "-j", "1", "-O0",
            "-Wno-PINCONNECTEMPTY", "-Wno-DECLFILENAME", "-Wno-TIMESCALEMOD", "-Wno-SYNCASYNCNET",
            "--top-module", TOP, "--Mdir", work / "obj", *sources,
        ], env=environment(tool), stdout=stream, stderr=subprocess.STDOUT)
    if build.returncode:
        raise SystemExit(build_log.read_text())
    maxrss, elapsed = (work / "build-resources.txt").read_text().split()
    results = []
    for seed, phase in PROFILES:
        run = subprocess.run([work / f"obj/V{TOP}", f"+SEED={seed}", f"+PHASE_FS={phase}"], cwd=work,
                             text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (work / f"run-{seed}.log").write_text(run.stdout)
        if run.returncode:
            raise SystemExit(run.stdout)
        results.append(verify(run.stdout, seed, phase, control))
    report = {
        "scope": "Synthetic original-count chroma and admission traffic through a dual-clock ordered FIFO seam",
        "physical_hardware": False, "original_camera_input_replayed": False,
        "clock_hz": CLOCKS, "forward_depth": 16, "reverse_depth": 2, "coefficient_payload_bits": 256,
        "combined_sony_control_sha256": COMBINED_SHA,
        "source_sha256": {path.name: digest(path) for path in (*sources, Path(__file__))},
        "build_resources": {"workers": 1, "maximum_rss_kib": int(maxrss), "elapsed_seconds": float(elapsed)},
        "profiles": results,
    }
    payload = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(payload)
    print(payload, end="")


if __name__ == "__main__":
    main()
