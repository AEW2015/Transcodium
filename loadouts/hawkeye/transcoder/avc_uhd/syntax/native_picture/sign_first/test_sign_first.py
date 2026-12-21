#!/usr/bin/env python3
"""Check both I16 SIGN-to-FIRST flavors with one directed Verilator build."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_sign_first import BASE_LEVEL, HERE, PINS, RESIDUAL, TURNOVER_SHA, controls, digest, sources


TOP = "sonyi16_sign_first_tb"
MAP_PINS = {
    "avc_cabac_i16_dc_map.sv": "5ef34ec3944a0ccd1f62727c37666401f101ea9ff20b56d1f99b7420397f67b8",
    "avc_cabac_i16_ac_map.sv": "d59ae80dfa27ccfd838414e3d4a20525108ddcd7cb1edabf0ec6720af80d5036",
}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    overlay = sources()
    turnover, _ = controls()
    leaf_sources = {BASE_LEVEL: turnover.encode(), **overlay}
    reference_maps = [RESIDUAL / name for name in MAP_PINS]
    if {path.name: digest(path.read_bytes()) for path in reference_maps} != MAP_PINS:
        raise ValueError("I16 residual maps differ from the pinned native controls")
    args.output.mkdir(mode=0o700)
    for name, body in leaf_sources.items():
        (args.output / name).write_bytes(body)
    bench = [HERE / f"{TOP}.{extension}" for extension in ("sv", "cpp")]
    helpers = run_path(str(RESIDUAL.parents[2] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    environment = helpers["verilator_environment"](verilator)
    warning_flags = ["--Wall", "-Wno-PINCONNECTEMPTY"]
    with (args.output / "build.log").open("xb") as log:
        for flavor in ("dc", "ac"):
            owner = f"avc_cabac_i16_luma_{flavor}"
            subprocess.run([verilator, "--lint-only", *warning_flags, "--top-module", owner,
                            *(args.output / name for name in overlay), *reference_maps], cwd=args.output,
                           env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
        names = [args.output / name for name in leaf_sources if "_level.sv" in name]
        subprocess.run([verilator, "--cc", "--exe", "--build", *warning_flags, "-j", "1",
                        "--Mdir", args.output / "obj", "--top-module", TOP, *names, *bench], cwd=args.output,
                       env=environment, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=100)
    run = subprocess.check_output([args.output / f"obj/V{TOP}"], text=True, timeout=20)
    (args.output / "replay.log").write_text(run)
    data = {label: [{name: int(value) for name, value in re.findall(r"(\w+)=(\d+)", line)}
                    for line in run.splitlines() if line.startswith(label + " ")]
            for label in ("READY", "FAULT")}
    if len(data["READY"]) != 4 or len(data["FAULT"]) != 2:
        raise ValueError("directed result does not cover both I16 flavors")
    receipt = {"schema": "hawkeye-sony-au0-i16-sign-first-directed-v1", "physical": False,
               "native_vcl_replayed": False, "control_source_sha256": {**PINS, **MAP_PINS},
               "turnover_control_sha256": TURNOVER_SHA,
               "candidate_source_sha256": {name: digest(body) for name, body in overlay.items()},
               "bench_sha256": {path.name: digest(path.read_bytes()) for path in bench},
               "stage_script_sha256": digest((HERE / "stage_sign_first.py").read_bytes()),
               "replay_log_sha256": digest(run.encode()), "block_owner_lint": ["dc", "ac"], "observations": data}
    (args.output / "sony-au0-i16-sign-first-directed.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(run, end="")


if __name__ == "__main__":
    main()
