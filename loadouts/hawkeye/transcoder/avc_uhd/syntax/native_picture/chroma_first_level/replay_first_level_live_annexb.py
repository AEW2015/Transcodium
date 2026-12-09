#!/usr/bin/env python3
"""Replay the staged retimed Sony AU0 through native Annex B and serial DDR publication."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess

from replay_au0_slice_schedule import COMMANDS, NATIVE, PINS, digest, require
from stage_first_level_live_annexb import live, serial


STAGE = "sony-au0-first-level-live-annexb-stage.json"
STAGE_SHA = "1187591e800b21e95240ebbaf8cb8983cfc9a61617a94b93792d98b5e02506aa"


def compile_model(args, build):
    helper = run_path(str(live.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    model = args.output / "obj" / f"V{serial.TOP}"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", model.parent,
                        "--top-module", serial.TOP, f"-I{build['include_directory']}", build["lint_configuration"],
                        *build["source_paths"]], stdout=log, stderr=subprocess.STDOUT,
                       env=helper["verilator_environment"](verilator), check=True, timeout=240)
    print(f"Sony live Annex B C++ linked, {resources.read_text().strip()}", flush=True)
    return model, resources.read_text().strip()


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "staged", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--gap", type=int, choices=(0, 3), default=0)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    require(digest(args.staged / STAGE) == STAGE_SHA and digest(NATIVE) == PINS[NATIVE] and
            digest(COMMANDS) == PINS[COMMANDS], "sealed live or native control differs")
    stage, native, source, commands, build = (json.loads(path.read_text()) for path in
        (args.staged / STAGE, NATIVE, serial.ORACLE, COMMANDS, args.staged / "live-build-inputs.json"))
    inputs = [Path(path) for path in (*build["source_paths"], build["driver_include"])]
    require(build["top"] == serial.TOP and len(inputs) == len(stage["source_sha256"]) and
            {path.name: digest(path) for path in inputs} == stage["source_sha256"] and
            digest(Path(build["lint_configuration"])) == "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245",
            "live compile input differs from the exact lint package")
    vectors = args.native / "private-picture-vectors.txt"
    annexb, stock = (args.oracle / name for name in ("au0.h264", "stock.i420"))
    require(digest(vectors) == stage["input_vectors_sha256"] and digest(annexb) == stage["input_annexb_sha256"] == source["annexb_sha256"] and
            digest(stock) == stage["stock_i420_sha256"] == source["stock_and_instrumented_i420_sha256"], "pinned Sony media differs")
    inventory = native["native_slice_boundaries"]
    serial.verify_packet(annexb, inventory)
    packets, _ = serial.packet(args, source, inventory[0])
    pps = serial.source_pps(packets)
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(memory >= 12 * 1024**2 + 1024**2 and free >= 8 * 1024**3 + 1024**3,
            "live one-worker build requires its projected memory and disk reserve")
    args.output.mkdir(mode=0o700)
    model, resources = compile_model(args, build)
    pixels, log = args.output / "private-ddr-i420.raw", args.output / "serial-live.log"
    with log.open("xb") as stream:
        run = subprocess.run([model, vectors, annexb, stock, pixels, str(args.gap)], cwd=args.output,
                             stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    lines = log.read_text().splitlines()
    require(run.returncode == 0 and lines, f"latest live Annex B replay failed: {' | '.join(lines[-5:])}")
    observed = serial.verify(lines, inventory, pps, annexb, pixels, stage["stock_i420_sha256"])
    window = [list(map(int, line.split())) for line in (args.output / "window-monitor.log").read_text().splitlines()]
    profiles = next(row["profile_by_vcl"] for row in commands["observations"] if row["gap_cycles"] == args.gap)
    for counter, expected, profile in zip(window, inventory, profiles, strict=True):
        arithmetic = profile["arithmetic_commands"]
        require(len(counter) == 8 and counter[:3] == [arithmetic[name] for name in ("decision", "bypass", "terminate")] and
                counter[-1] == expected["ending_cabac_bits"], "latest live logical CABAC totals differ")
    result = {"schema": "hawkeye-sony-au0-first-level-live-annexb-v1", "physical": False, "access_unit": 0,
              "one_decoder_instance": True, "decoder_reset_between_slices": False, "full_original_annexb": True,
              "serial_slice_admission": True, "ready_valid_gap": args.gap, "modeled_ddr_stalls": True,
              "shared_ddr_arbitration": "locked round-robin AW/W pair grants over eight raster writers, B returns tagged by epoch and writer",
              "staging_receipt_sha256": STAGE_SHA, "source_sha256": stage["source_sha256"],
              "input_annexb_sha256": stage["input_annexb_sha256"], "native_vectors_sha256": stage["input_vectors_sha256"],
              "build_mem_available_before_compile_kib": memory, "build_disk_free_before_compile_bytes": free,
              "build_resources": resources, "model_sha256": digest(model), "replay_log_sha256": digest(log), "observed": observed}
    (args.output / "sony-au0-first-level-live-annexb.json").write_text(json.dumps(result, indent=2) + "\n")
    print(next(line for line in lines if line.startswith("PICTURE ")), flush=True)


if __name__ == "__main__":
    main()
