#!/usr/bin/env python3
"""Stage and replay the checked P8 Bank A read-token cut on the verify-response profile."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess

import replay
from stage_p8_read_token import ARBITER, BASE, checked_candidate, digest, replace


HERE = Path(__file__).resolve().parent
VARIANT = "verify-response"
PROFILE = "hevc-avc-1080p-native-duplex-verify-response"
TOP = "hawkeye_prores_av1_fit.sv"
QSF = "hawkeye_prores_av1_fit.qsf"
BOARD_TOP = "hawkeye_pio_replay_tb"
MEMORY_PIN = "4c1fad013e0883f77385c87f07c8e4f57eb1bd6931a619e08b2ff2c9c31e70de"
DEFAULT_PROOF = HERE / "p8-read-token-directed.json"


def stage(control, output, leaf_proof):
    arguments, parent_recipe = replay.check_project(control, replay.RECIPES, "avc", VARIANT)
    manifest = json.loads((replay.RECIPES / PROFILE / "manifest.json").read_text())
    updated = checked_candidate((control / ARBITER).read_bytes(), leaf_proof)
    identity = {"parent_base_id": BASE, "parent_recipe_sha256": parent_recipe, "read_token_sha256": digest(updated)}
    base_id = digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    top = replace((control / TOP).read_text(), f"256'h{BASE}", f"256'h{base_id}").encode()
    sources = {name: (control / name).read_bytes() for name in manifest["source_files"] if name != QSF + ".in"}
    for name, data in sources.items():
        replay.require(digest(data) == manifest["source_files"][name], f"P8 source changed while staging {name}")
    sources.update({ARBITER: updated, TOP: top, QSF: (control / QSF).read_bytes()})
    output.mkdir(parents=True)
    for name, contents in sources.items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    preparation = {"scope": "checked P8 read-token source deck", "expected_base_id": base_id, "identity": identity,
                   "boot_persona_id": 8, "leaf_proof_sha256": replay.digest(leaf_proof),
                   "direct_files": {name: digest(data) for name, data in sources.items()}}
    (output / "preparation.json").write_text(json.dumps(preparation, indent=2, sort_keys=True) + "\n")
    return preparation, arguments


def relocated(argument, control, project):
    prefix = "-I" if argument.startswith("-I") else ""
    path = Path(argument[len(prefix):])
    return prefix + str(project / path.relative_to(control)) if path.is_relative_to(control) else argument


def compare_events(reference, result):
    text = reference.read_text()
    origin = int(replay.helper.one_match(r"^HEVC_DUPLEX_RELEASE_START ns=(\d+)$", text))
    releases = [origin + index * 1_000_000_000 // replay.RATE for index in range(replay.COUNT)]
    control = {"RELEASE": releases}
    for name in result["absolute_time_ns"].keys() - {"RELEASE"}:
        observed = [tuple(map(int, match)) for match in re.findall(rf"^HEVC_DUPLEX_{name} sequence=(\d+) bytes=\d+ ns=(\d+)$", text, re.M)]
        replay.require([index for index, _ in observed] == list(range(replay.COUNT)), f"missing prior P8 {name} phase")
        control[name] = [stamp for _, stamp in observed]
    replay.require(control["RELEASE"] == result["absolute_time_ns"]["RELEASE"], "absolute 32 Hz release grid changed")
    delta = {name: [now - old for now, old in zip(values, control[name], strict=True)]
             for name, values in result["absolute_time_ns"].items()}
    return {"trace_sha256": replay.digest(reference), "checked_events": sum(map(len, delta.values())),
            "max_absolute_delta_ns": max(abs(difference) for group in delta.values() for difference in group),
            "phase_deltas_ns": delta}


def run(control, oracles, output, leaf_proof, verilator, ffmpeg, jm, control_transcript=None):
    rows = replay.fixture("avc", oracles)
    project = output / "project"
    preparation, arguments = stage(control, project, leaf_proof)
    model = output / "model"
    fixture = replay.prepare_model(model, "avc", oracles, rows, VARIANT)
    sources = [relocated(argument, control, project) for argument in arguments]
    replay.require(str(project / ARBITER) in sources and str(project / TOP) in sources, "P8 replay missed the updated source")
    required = [replay.checked(replay.COMMON / "rtl" / name, pin) for name, pin in replay.COMMON_PINS.items()]
    memory = replay.checked(HERE / "rtl/memory.sv", MEMORY_PIN)
    ram = replay.explicit_ram_model(VARIANT)
    tool = replay.helper.resolve_tool(verilator)
    ffmpeg = replay.helper.resolve_tool(ffmpeg)
    jm = replay.helper.resolve_tool(str(jm))
    jm_config = jm.with_name("decoder.cfg").resolve(strict=True)
    obj = model / "obj"
    build = [tool, "--binary", "-j", "1", "--timing", "--assert", "-Wno-fatal", "--top-module", BOARD_TOP,
             "--Mdir", obj, "-CFLAGS", "-O2", f"-I{model}", *sources, *ram, required[0], memory, required[1], model / "board_tb.sv"]
    replay.helper.run_logged(build, project, model / "build.log", replay.helper.verilator_environment(tool))
    capture = model / "capture.h264"
    transcript = model / "run.log"
    replay.helper.run_logged([obj / f"V{BOARD_TOP}", f"+fixture={fixture}", f"+capture={capture}", "+timeout-ns=1920000000"],
                             project, transcript)
    result = replay.score(transcript, capture, rows, "avc", str(ffmpeg), None, jm, VARIANT)
    replay.require(result["modeled_pace_pass"] and result["stock_i420_sha256"] == {"ffmpeg": replay.I420_SHA, "jm": replay.I420_SHA},
                   "the P8 camera cadence or independent decode gate failed")
    result.update(scope="P8 board-top read-token RTL replay", base_id=preparation["expected_base_id"], parent_base_id=BASE,
                  physical_hardware=False, source_identity=preparation["identity"],
                  leaf_proof_sha256=preparation["leaf_proof_sha256"],
                  candidate_top_sha256=preparation["direct_files"][TOP],
                  harness_sha256=replay.digest(model / "board_tb.sv"),
                  decoder_tools_sha256={"ffmpeg": replay.digest(ffmpeg), "jm": replay.digest(jm), "jm_config": replay.digest(jm_config)})
    if control_transcript is not None:
        result["control_comparison"] = compare_events(control_transcript, result)
    proof = model / "result.json"
    proof.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return proof


def main():
    parser = ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("stage", "replay"):
        command = actions.add_parser(action)
        command.add_argument("control", type=Path, help="host-prepared P8 verify-response project")
        command.add_argument("output", type=Path, help="fresh source or replay directory")
        command.add_argument("--leaf-proof", type=Path, default=DEFAULT_PROOF)
    command.add_argument("--oracles", type=Path, required=True)
    command.add_argument("--ldecod", type=Path, required=True, help="JM decoder with the adjacent decoder.cfg")
    command.add_argument("--ffmpeg", default="ffmpeg")
    command.add_argument("--verilator", default="verilator")
    command.add_argument("--control-transcript", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "stage":
            result, _ = stage(args.control.resolve(), args.output.resolve(), args.leaf_proof.resolve())
            print(result["expected_base_id"])
        else:
            print(run(args.control.resolve(), args.oracles.resolve(), args.output.resolve(), args.leaf_proof.resolve(),
                      args.verilator, args.ffmpeg, args.ldecod, args.control_transcript))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
