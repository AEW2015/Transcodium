#!/usr/bin/env python3
"""Pair and replay the proof-gated q116 pixel FDCT multiplier ports."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
import sys

from stage_p1_q116_coeff_timing import NARROW_IDCT
from stage_p1_wide_av1 import DECKS, HERE, canonical, paired_sources, sha, verified_linux_inputs, write_profile
from stage_q116_fdct_timing import PROFILE
from test_q116_fdct_width import PROOF, sources as width_sources


FORWARD = "10e5d2de12ab9346c7611fec82e28de4c9623cb3fd5b9707facd426fcb2adcf1"
WIDTH_RTL_RECEIPT = HERE / "p1-q116-fdct-width-rtl-result.json"
FORWARD_MODEL_RECEIPT = HERE / "p1-q116-fdct-timing-model-result.json"
MULTIPLIER = {"data_bits": 18, "weight_bits": 15, "parameter": "PROVEN_8BIT_RESIDUAL", "value": 1}
PIXEL_WRAPPER = "codec-rtl/p1-stripe/av1_fdct_square.sv"


def checked_sources(narrow_project, forward_project, tested_directory=None):
    """Return only the three proved transform source replacements."""
    proof = WIDTH_RTL_RECEIPT.read_bytes()
    receipt = json.loads(proof)
    files = {str(name): data for name, data in width_sources(narrow_project, forward_project).items()}
    if (receipt["physical_hardware"] or receipt["routed_timing"] or
            receipt["width_proof_sha256"] != sha(PROOF.read_bytes()) or
            receipt["candidate_sources_sha256"] != {name: sha(data) for name, data in files.items()}):
        raise ValueError("the optional width sources differ from their interval and RTL receipts")
    if tested_directory is not None and any((tested_directory / Path(name).name).read_bytes() != data
                                            for name, data in files.items()):
        raise ValueError("the staged forward width differs from the exact tested source directory")
    return files, {**MULTIPLIER, "interval_proof_sha256": receipt["width_proof_sha256"],
                   "directed_replay_sha256": sha(proof)}


def stage(narrow, forward, output, tested_directory=None):
    parent, preparation, verify = paired_sources(narrow)
    forward_id, _, _ = paired_sources(forward)
    profile = json.loads((narrow / "profile.json").read_text())
    current = profile["source_identity"]
    if (parent != NARROW_IDCT or forward_id != FORWARD or profile["base_id"] != parent or
            sha(canonical(current)) != parent):
        raise ValueError("expected the exact narrow inverse and proved wide forward pair")
    changes, metadata = checked_sources(narrow / "fit-project", forward / "fit-project", tested_directory)
    if (changes, metadata) != checked_sources(narrow / "model-project", forward / "model-project", tested_directory):
        raise ValueError("the forward width differs between the fit and model projects")
    host, firmware = verified_linux_inputs(narrow, current)
    identity = {**current, "parent": parent, "forward_transform": PROFILE, "fdct_multiplier_width": metadata,
                "scope": "P1 q116 proof-gated 18×15 forward DCT in the pixel residual path",
                "rtl_changes_sha256": {**current["rtl_changes_sha256"],
                                       **{name: sha(data) for name, data in changes.items()}}}
    return write_profile(narrow, output, preparation, verify, identity, changes, host, firmware)


def mixer(candidate, scaler_capture, control_capture, output, verilator, ffmpeg):
    base, preparation, _ = paired_sources(candidate)
    identity = json.loads((candidate / "profile.json").read_text())["source_identity"]
    width = identity["fdct_multiplier_width"]
    expected = json.loads(WIDTH_RTL_RECEIPT.read_text())["candidate_sources_sha256"]
    proved = {name: sha((candidate / DECKS[1] / name).read_bytes()) for name in expected}
    if (any(width[key] != value for key, value in MULTIPLIER.items()) or
            width["directed_replay_sha256"] != sha(WIDTH_RTL_RECEIPT.read_bytes()) or
            width["interval_proof_sha256"] != sha(PROOF.read_bytes()) or proved != expected or
            preparation[DECKS[1]]["direct_files"].get(PIXEL_WRAPPER) != expected[PIXEL_WRAPPER] or
            b".PROVEN_8BIT_RESIDUAL(1'b1)" not in (candidate / DECKS[1] / PIXEL_WRAPPER).read_bytes()):
        raise ValueError("the exact pixel wrapper must enable the proved 18×15 multiplier")

    replay = HERE / "replay_q116_coeff_timing_mixer.py"
    runner_sha = sha(replay.read_bytes())
    subprocess.run([sys.executable, replay, candidate, scaler_capture, control_capture, output,
                    "--verilator", verilator, "--ffmpeg", ffmpeg, "--frames", "4"], check=True)

    raw = output / "result.json"
    actual = json.loads(raw.read_text())
    control = json.loads(FORWARD_MODEL_RECEIPT.read_text())["hard_mixer"]
    keys = ("frames", "capture_sha256", "stock_i420_sha256", "maximum_release_cycles", "cycles_inside_32_hz",
            "modeled_worst_fps", "peak_tile_bytes", "packets")
    if (actual["candidate_base_id"] != base or actual["physical_hardware"] or sha(replay.read_bytes()) != runner_sha or
            any(actual["source_overrides_sha256"].get(name) != digest for name, digest in proved.items()) or
            any(actual[key] != control[key] for key in keys)):
        raise ValueError("the pixel FDCT width changed the exact wide forward mixer output or cycle count")
    receipt = {"scope": "Proof-gated q116 18×15 pixel FDCT, exact four-picture mixer comparison",
               "base_id": base, "source_parent": identity["parent"], "control_base_id": FORWARD,
               "physical_hardware": False, "routed_timing": False, "multiplier": width,
               "proved_source_sha256": proved, "canonical_mixer_runner_sha256": runner_sha,
               "wrapper_source_override": PIXEL_WRAPPER, "raw_mixer_result_sha256": sha(raw.read_bytes()),
               "wide_forward_mixer_receipt_sha256": sha(FORWARD_MODEL_RECEIPT.read_bytes()), "mixer": actual}
    (output / "width-result.json").write_text(json.dumps(receipt, indent=2) + "\n")


def main():
    parser = ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    stage_parser = subcommands.add_parser("stage")
    path = lambda value: Path(value).resolve()
    for name in ("narrow", "forward", "output"):
        stage_parser.add_argument(name, type=path)
    stage_parser.add_argument("--tested-directory", type=path)
    mixer_parser = subcommands.add_parser("mixer")
    for name in ("candidate", "scaler_capture", "control_capture", "output"):
        mixer_parser.add_argument(name, type=path)
    mixer_parser.add_argument("--verilator", default="verilator")
    mixer_parser.add_argument("--ffmpeg", required=True)
    args = parser.parse_args()
    if args.action == "stage":
        print(stage(args.narrow, args.forward, args.output, args.tested_directory)["base_id"])
    else:
        mixer(args.candidate, args.scaler_capture, args.control_capture, args.output, args.verilator, args.ffmpeg)


if __name__ == "__main__":
    main()
