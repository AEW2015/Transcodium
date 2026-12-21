#!/usr/bin/env python3
"""Measure reference-cache traffic and latency on the verified Sony P and B macroblocks."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
RECON = HERE.parent / "reconstruct"
sys.path.insert(0, str(RECON))
import test_sony_inter_reconstruct as base
from stage_cached_inter import TOP, stage_driver, stage_top


SEALED = RECON / "sony-native-inter-reconstruction.json"


def build(work, verilator, prior_sources):
    entropy, outer = base.stage_entropy(base.SYNTAX / "pb_mb_type_replay_top.sv",
                                        base.MVD / "sony_first_mvd_motion_tb.sv", work)
    driver = base.stage_driver(base.MOTION / "avc_uhd_inter_first_predict_tb.cpp", work)
    generated = {path.name: path for path in (entropy, outer, driver)}
    lookup = [RECON, base.MVD, base.MOTION, base.SYNTAX, base.SYNTAX / "native_first",
              base.AVC, base.AVC / "residual", base.row.CABAC]
    sealed_sources = []
    for name, expected in prior_sources.items():
        candidates = [generated[name]] if name in generated else [folder / name for folder in lookup if (folder / name).is_file()]
        base.require(len(candidates) == 1 and base.digest(candidates[0]) == expected, f"sealed reconstruction source differs: {name}")
        sealed_sources.append(candidates[0])
    sources = [stage_top(outer, work), stage_driver(driver, work), HERE / "avc_uhd_inter_reference_cache.sv"]
    sources.extend(path for path in sealed_sources if path not in (outer, driver) and path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(base.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", work / "obj", "--top-module", TOP, f"-I{base.row.CABAC}", lint, *sources],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    sources.extend(path for path in sealed_sources if path.suffix == ".svh")
    return work / "obj" / f"V{TOP}", {path.name: base.digest(path) for path in sources}


def measure(executable, work, reference, vectors, gap, enabled):
    output = subprocess.check_output([executable, reference, vectors, str(gap), str(int(enabled))], text=True, timeout=40)
    (work / f"cache-{int(enabled)}-gaps-{gap}.log").write_text(output)
    results = {}
    for line in output.splitlines():
        au, pixels, mvd_commits, fetches, clamps, tail_commits, *rest = map(int, line.split())
        header_stalls, residual_stalls, end_stalls, recon_stalls, logical, unique, hits, prediction_cycles, total_cycles = rest
        base.require((pixels, mvd_commits, clamps, tail_commits, logical, unique) == {
            1: (384, 16, 992, 78, 9728, 501), 3: (384, 2, 0, 79, 384, 384),
        }[au], "cache run differs from sealed motion/reconstruction case")
        expected_traffic = (unique, logical - unique) if enabled else (logical, 0)
        base.require((fetches, hits) == expected_traffic, "unexpected physical read count or cache hit count")
        stalls = (header_stalls, residual_stalls, end_stalls, recon_stalls)
        base.require(all(stalls) if gap else not any(stalls), "expected exercise of all downstream stall points")
        results[au] = {"native_au": au, "prediction_pixels_matched": pixels, "reconstructed_pixels_matched": pixels,
                       "predictor_reference_requests": logical, "unique_reference_coordinates": unique,
                       "external_reference_requests": fetches, "cache_hits": hits,
                       "clamped_predictor_requests": clamps, "cycles_mvd_accept_to_prediction_done": prediction_cycles,
                       "cycles_mvd_accept_to_reconstruction_done": total_cycles,
                       "stall_cycles": dict(zip(("header", "residual", "terminate", "reconstruction"), stalls, strict=True))}
    base.require(sorted(results) == [1, 3], "expected first B and P original cases")
    return results


def control_tests(work, verilator):
    testbench = HERE / "cache_control_tb.sv"
    rtl = HERE / "avc_uhd_inter_reference_cache.sv"
    env = runpy.run_path(str(base.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "control-build.log").open("wb") as output:
        subprocess.run([verilator, "--binary", "--timing", "--Wall", "-j", "1", "--Mdir", work / "control-obj",
                        "--top-module", testbench.stem, rtl, testbench],
                       env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=120)
    output = subprocess.check_output([work / "control-obj" / f"V{testbench.stem}"], text=True, timeout=10)
    (work / "control-tests.log").write_text(output)
    base.require("17 cache control transactions passed" in output, "cache control regression did not pass")
    return {"transactions_passed": 17, "testbench_sha256": base.digest(testbench),
            "scope": ["same-slot address collisions", "chroma plane isolation", "foreign handle bypass",
                      "same-handle macroblock invalidation", "fetch error retry", "backpressure"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("verified_reconstruction_work", type=lambda value: Path(value).resolve())
    parser.add_argument("--reference", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work
    work.mkdir(mode=0o700, parents=True)
    prior = args.verified_reconstruction_work
    receipt = json.loads(SEALED.read_text())
    base.require(base.digest(prior / SEALED.name) == base.digest(SEALED), "verify the original reconstruction vectors first")
    reference = args.reference or prior / "private-au0-reference.i420"
    base.require(base.digest(reference) == receipt["native_reference_i420_sha256"], "original reference picture differs")
    vectors = prior / "private-inter-vectors.txt"
    verilator = Path(shutil.which(args.verilator) or args.verilator).absolute()
    executable, compiled = build(work, verilator, receipt["compiled_sources_sha256"])
    runs = []
    for gap in (0, 3):
        uncached = measure(executable, work, reference, vectors, gap, False)
        cached = measure(executable, work, reference, vectors, gap, True)
        base.require(uncached[3] == cached[3], "integer bypass changed the original P path")
        deltas = {}
        for metric in ("external_reference_requests", "cycles_mvd_accept_to_prediction_done",
                       "cycles_mvd_accept_to_reconstruction_done"):
            deltas[metric] = uncached[1][metric] - cached[1][metric]
            minimum = 1 if gap or metric == "external_reference_requests" else 0
            base.require(deltas[metric] >= minimum, f"fractional B regressed or did not improve {metric}")
        runs.append({"configured_gap_cycles": gap, "uncached": list(uncached.values()), "cached": list(cached.values()),
                     "fractional_b_reductions": deltas})
    output = work / "sony-inter-reference-cache.json"
    output.write_text(json.dumps({
        "scope": "Original Sony B and P macroblock reference-cache traffic and model cycles",
        "physical_hardware": False, "sealed_reconstruction_receipt_sha256": base.digest(SEALED),
        "reference_i420_sha256": base.digest(reference), "compiled_sources_sha256": compiled,
        "directed_control_tests": control_tests(work, verilator), "observations": runs,
    }, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
