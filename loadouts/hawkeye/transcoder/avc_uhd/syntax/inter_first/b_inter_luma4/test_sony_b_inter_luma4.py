#!/usr/bin/env python3
"""Verify native B Direct inter 4x4 followed by Direct inter 8x8."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_b_inter_luma4 import FULL, HERE, LAST, LOG, PREFIX, SOURCE, START, TARGET, span
from stage_b_inter_luma4 import P_STAGE, shared, stage_driver, stage_entropy, stage_tail, stage_top
import test_sony_b_intra_span as prior


BASE, RECT, TOP = prior.BASE, prior.RECT, prior.TOP
P_PROOF = P_STAGE / "sony-p-inter-luma4-mb8674.json"


def build(args, sealed):
    direct = RECT.split.prior.direct
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    lookup = [args.span_work, args.intra_work, args.dispatch_work, args.raster_work, args.grid_work,
              prior.INTER / "intra_chroma", direct.RECON, direct.NEXT, BASE.MVD, BASE.MOTION, BASE.SYNTAX,
              BASE.SYNTAX / "native_first", BASE.SYNTAX / "intra8_two_edges", BASE.AVC, BASE.AVC / "residual",
              BASE.row.CABAC, RECT.split.prior.QPEL, RECT.split.prior.DIRECT_PROOF.parent]
    sources = {}
    for name, expected in sealed["compiled_sources_sha256"].items():
        compatible = [folder / name for folder in lookup if (folder / name).is_file() and BASE.digest(folder / name) == expected]
        BASE.require(compatible, f"sealed B source differs: {name}")
        sources[name] = compatible[0]
    work = args.work
    staged = [stage_entropy(sources.pop("pb_b_intra_replay_top.sv"), work), stage_top(sources.pop(f"{TOP}.sv"), work),
              stage_driver(sources.pop(f"{TOP}.cpp"), work), stage_tail(sources.pop("avc_cabac_b_raster_tail.sv"), work),
              shared.stage_reconstruction(sources.pop("avc_uhd_inter_transform8_reconstruct.sv"), work)]
    p_hashes = json.loads(P_PROOF.read_text())["compiled_sources_sha256"]
    shared_sources = [P_STAGE / f"{name}.sv" for name in ("avc_cabac_inter4_macroblock420", "avc_uhd_inter_luma4_chunks",
                                                        "avc_uhd_p_raster_luma_flags")]
    shared_sources += [BASE.AVC / "residual" / f"{name}.sv" for name in ("avc_cabac_inter_luma4", "avc_cabac_i16_dc_map")]
    shared_sources.append(direct.RECON / "avc_uhd_inter_luma4_reconstruct.sv")
    for path in shared_sources:
        BASE.require(BASE.digest(path) == p_hashes[path.name], f"shared inter 4x4 source differs: {path.name}")
    staged.extend(shared_sources)
    for name in ("b_intra_case.inc", "b_intra_predict.inc"):
        shutil.copyfile(sources.pop(name), work / name)
    staged.extend(path for path in sources.values() if path.suffix != ".svh")
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule WIDTH -file "*/avc_uhd_dc_transform.sv"\n')
    env = runpy.run_path(str(BASE.AVC.parents[1] / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "rtl-build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", work / "obj",
                        "--top-module", TOP, f"-I{BASE.row.CABAC}", lint, *staged], env=env(verilator),
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
    staged.extend(path for path in sources.values() if path.suffix == ".svh")
    staged.extend(work / name for name in ("b_intra_case.inc", "b_intra_predict.inc"))
    return work / "obj" / f"V{TOP}", {path.name: BASE.digest(path) for path in staged}


def replay(args, executable, stimulus, rows, previous):
    intra = args.intra_work / "private-b-native-intra-vector.txt"
    BASE.require(BASE.digest(intra) == prior.INTRA_VECTOR_SHA256, "sealed original intra vector changed")
    observations = []
    for gap, baseline in zip((0, 3), previous["observations"], strict=True):
        log = args.work / f"gaps-{gap}.log"
        with log.open("x") as output:
            subprocess.run([executable, args.reference, str(gap), intra, stimulus], stdout=output,
                           stderr=subprocess.STDOUT, check=True, timeout=480)
        lines = log.read_bytes().splitlines(keepends=True)
        prefix_count = TARGET - START + 1
        BASE.require(len(lines) == prefix_count + 3 and
                     sha256(b"".join(lines[:prefix_count])).hexdigest() == baseline["verilator_log_sha256"] and
                     lines[prefix_count].split() == [b"INTER4", str(TARGET).encode(), b"26", b"15", b"15"],
                     "sealed B span or 26-slot inter 4x4 retirement differs")
        target, following = [list(map(int, line.split())) for line in lines[-2:]]
        BASE.require(target[:4] == [span.narrow.picture.NATIVE_AU, TARGET, 384, 0] and
                     following[:4] == [span.narrow.picture.NATIVE_AU, LAST, 384, 0] and
                     not rows[-1]["mvd_context_updates"] and
                     all(all(values[7:]) if gap else not any(values[7:]) for values in (target, following)),
                     "original B Direct inter4/8 transition or stall schedule differs")
        observations.append({"gap_cycles": gap, "sealed_prefix_log_sha256": baseline["verilator_log_sha256"],
                             "verified_macroblocks": LAST - START + 1,
                             "target": {"prediction_samples": target[2], "reconstruction_samples": target[2],
                                        "reference_fetches": target[4], "mvd_context_commits": target[3], "residual_slots": 26,
                                        "left_cbf": 15, "top_cbf": 15, "tail_context_commits": target[6]},
                             "following": {"prediction_samples": following[2], "reconstruction_samples": following[2],
                                           "reference_fetches": following[4], "residual_slots": 14, "tail_context_commits": following[6]},
                             "verilator_log_sha256": BASE.digest(log)})
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "fixture", "headers", "prefix", "reference", "oracle_work", "grid_work", "raster_work",
                 "dispatch_work", "intra_work", "span_work"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    args.work.mkdir(mode=0o700, parents=True)
    source_path = HERE / SOURCE
    source = json.loads(source_path.read_text())
    previous = json.loads(PREFIX.read_text())
    inventory = args.oracle_work / FULL
    manifest_path = args.fixture / "packet_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    original_reference = json.loads(RECT.split.DIRECT.toprow.SEALED.read_text())
    picture = json.loads(span.narrow.SOURCE.read_text())
    BASE.require(BASE.digest(inventory) == source["source_inventory_sha256"] and BASE.digest(PREFIX) == source["prior_b_span_rtl_sha256"] and
                 BASE.digest(args.prefix) == picture["native_prefix_sha256"] and
                 BASE.digest(manifest_path) == original_reference["packet_manifest_sha256"] and
                 BASE.digest(args.reference) == original_reference["native_reference_i420_sha256"], "expected sealed original B inputs")
    identity = span.narrow.picture.picture_headers(args.headers, args.fixture, manifest)[2]
    rows = json.loads(inventory.read_text())
    stock = span.stock_span(args.ffmpeg, args.prefix, manifest, count=LAST - START + 1)
    weights = sorted((pos, value) for category, _, pos, value in BASE.expected_from_trace(args.headers)[3][2] if category == 3)
    BASE.require([pos for pos, _ in weights] == list(range(16)), "missing native inter luma 4x4 scaling matrix")
    luma4_weights = bytes(value for _, value in weights)
    bound = {"native_window_bytes": previous["cabac_window_bytes"], "native_window_sha256": previous["cabac_window_sha256"]}
    stimulus, cabac = prior.vectors(args, rows, manifest, stock, identity, bound, oracle_log=LOG, luma4_weights=luma4_weights)
    executable, compiled = build(args, previous)
    observations = replay(args, executable, stimulus, rows, previous)
    output = args.work / "sony-b-inter-luma4.json"
    output.write_text(json.dumps({"native_au": span.narrow.picture.NATIVE_AU, "physical_hardware": False,
                                  "checkpoint_seeded": False, "first_mb": START, "last_mb": LAST,
                                  "source_sha256": BASE.digest(source_path), "previous_b_span_sha256": BASE.digest(PREFIX),
                                  "shared_p_inter4_proof_sha256": BASE.digest(P_PROOF),
                                  "cabac_window_bytes": len(cabac), "cabac_window_sha256": sha256(cabac).hexdigest(),
                                  "inter_luma4_scaling_list_sha256": sha256(luma4_weights).hexdigest(),
                                  "target": source["target"], "following": source["following"],
                                  "compiled_sources_sha256": compiled, "observations": observations}, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
