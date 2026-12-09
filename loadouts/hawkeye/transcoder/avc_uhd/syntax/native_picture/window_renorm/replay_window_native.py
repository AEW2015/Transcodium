#!/usr/bin/env python3
"""Compare the bounded CABAC windows on the original slowest Sony AU0 slice."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess

from stage_window_native import driver, entropy


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
NATIVE = HERE.parent / "sony-native-i-picture-reproduction.json"
CONTROL = HERE.parent / "context_handoff/sony-au0-context-handoff.json"
TOP = "sony_native_row_pixels_tb"
ENTROPY = "avc_i_row_cross_entropy.sv"
FIRST_MB = 12000
GAP = 3
BUDGET = 3_906_250
RESULT = "sony-au0-window-vcl4.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def source_path(name, expected, args):
    paths = [args.native / name, args.context / name, args.bypass / name, *AVC.rglob(name)]
    for path in paths:
        if path.is_file() and digest(path) == expected:
            return path.resolve()
    raise ValueError(f"could not find sealed source {name}")


def compile_model(args, work, sealed, fuse):
    source_map = {}
    ignored = ("avc_cabac_bin_decoder.sv", "au0_cycle_profile.sv", "au0_context_handoff_profile.sv")
    for name, expected in sealed["compiled_rtl_sha256"].items():
        if name in ignored:
            continue
        original = source_path(name, expected, args)
        if name in (ENTROPY, f"{TOP}.cpp"):
            path = work / name
            text = original.read_text()
            path.write_text(entropy(text, fuse) if name == ENTROPY else driver(text))
            source_map[name] = path
        else:
            source_map[name] = original
    for name in ("avc_cabac_bin_decoder_window.sv", "avc_cabac_window_reservoir.sv", "au0_window_monitor.sv"):
        source_map[name] = HERE / name
    helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helper["resolve_tool"](args.verilator)
    options = [verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
               "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", work / "obj",
               "--top-module", TOP, f"-I{AVC / 'cabac'}", args.native / "lint.vlt", *source_map.values()]
    with (work / "build.log").open("xb") as log:
        subprocess.run(options, stdout=log, stderr=subprocess.STDOUT, env=helper["verilator_environment"](verilator),
                       check=True, timeout=240)
    return work / "obj" / f"V{TOP}", {name: digest(path) for name, path in source_map.items()}


def replay(work, model, vectors, vcl, control, profile, stock):
    log, capture = work / "model.log", work / "private-vcl4.i420"
    with log.open("xb") as stream:
        process = subprocess.run([model, vectors, str(GAP), capture, str(FIRST_MB)], cwd=work, stdout=stream,
                                 stderr=subprocess.STDOUT, timeout=350)
    lines = log.read_text().splitlines()
    require(process.returncode == 0, lines[-1] if lines else "native VCL4 model exited without a diagnostic")
    first, mbs, pixels, cycles = map(int, lines[-1].split())
    require(first == FIRST_MB and mbs == vcl["macroblocks"] and pixels == len(stock) and capture.read_bytes() == stock,
            "native VCL4 raster or macroblock span differs from sealed stock")
    counts = list(map(int, (work / "window-monitor.log").read_text().split()))
    decisions, bypasses, terminates, staged, fused, wait, multibit, bits = counts
    expected = profile["arithmetic_commands"]
    require((decisions, bypasses, terminates) == tuple(expected[key] for key in ("decision", "bypass", "terminate")) and
            bits == vcl["ending_cabac_bits"], "native CABAC operation count or terminal bit position changed")
    serial_renorm = profile["arithmetic_phase_cycles"]["renormalize"]
    return {"slice_cycles": cycles, "cycles_saved": control["cycles_through_last_pixels"] - cycles,
            "matching_macroblocks": mbs, "stock_i420_bytes": pixels, "stock_i420_sha256": digest(capture),
            "model_log_sha256": digest(log), "decision_commands": decisions, "bypass_commands": bypasses,
            "terminate_commands": terminates, "cabac_bits_consumed": bits, "staged_renormalizations": staged,
            "fused_renormalizations": fused, "multi_bit_renormalizations": multibit, "window_wait_cycles": wait,
            "renorm_stage_cycles_including_wait_upper_bound": staged + wait,
            "original_serial_renormalization_cycles": serial_renorm,
            "optimistic_cycles_with_one_command_per_clock": decisions + bypasses + terminates + staged,
            "optimistic_margin_at_one_command_per_clock": BUDGET - decisions - bypasses - terminates - staged}


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("oracle", "native", "context", "bypass", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    native, sealed = (json.loads(path.read_text()) for path in (NATIVE, CONTROL))
    require(digest(args.native / NATIVE.name) == digest(NATIVE) == sealed["fresh_native_proof_sha256"] and
            digest(args.context / CONTROL.name) == digest(CONTROL), "native AU0 or context handoff proof differs")
    vectors = args.native / "private-picture-vectors.txt"
    require(digest(vectors) == sealed["native_vectors_sha256"], "sealed original AU0 vectors differ")
    stock = (args.oracle / "stock.i420").read_bytes()
    require(sha256(stock).hexdigest() == native["stock_i420_sha256"], "independent full stock AU0 changed")
    case = next(s for s in sealed["observations"] if s["gap_cycles"] == GAP)
    vcl = next(s for s in native["native_slice_boundaries"] if s["first_mb"] == FIRST_MB)
    control = next(s for s in case["slices"] if s["first_mb"] == FIRST_MB)
    profile = next(s for s in case["profile_by_vcl"] if s["first_mb"] == FIRST_MB)
    full_y = 3840 * 2160
    first_y = FIRST_MB // 240 * 16 * 3840
    strip_y = vcl["macroblocks"] // 240 * 16 * 3840
    strip_c = strip_y // 4
    cb, cr = full_y + first_y // 4, full_y + full_y // 4 + first_y // 4
    strip = stock[first_y:first_y + strip_y] + stock[cb:cb + strip_c] + stock[cr:cr + strip_c]
    args.output.mkdir(mode=0o700)
    result = {"schema": "hawkeye-sony-au0-cabac-window-vcl4-v1", "physical": False, "gap_cycles": GAP,
              "native_au": 0, "native_vcl": 4, "first_mb": FIRST_MB, "last_mb": vcl["actual_end_mb"],
              "original_positive_terminate": [vcl[key] for key in ("actual_end_mb", "ending_cabac_bits",
                                                                  "ending_range", "ending_offset", "picked_source_terminate_bin")],
              "sealed_context_handoff_sha256": digest(CONTROL), "baseline_slice_cycles": control["cycles_through_last_pixels"],
              "legacy_feeder_refill_bits_per_cycle": 1, "window_buffer_bits": 16, "budget_cycles": BUDGET, "results": {}}
    for name, fuse in (("staged", False), ("fused", True)):
        work = args.output / name
        work.mkdir(mode=0o700)
        model, compiled = compile_model(args, work, sealed, fuse)
        outcome = replay(work, model, vectors, vcl, control, profile, strip)
        outcome["compiled_sha256"] = compiled
        result["results"][name] = outcome
        (args.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
        print(f"{name}: {outcome['slice_cycles']:,} cycles, {outcome['staged_renormalizations']:,} staged and "
              f"{outcome['fused_renormalizations']:,} fused renorms, {outcome['window_wait_cycles']:,} source wait clocks",
              flush=True)


if __name__ == "__main__":
    main()
