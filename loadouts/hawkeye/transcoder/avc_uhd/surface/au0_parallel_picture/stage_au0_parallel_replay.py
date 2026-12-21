#!/usr/bin/env python3
"""Generate the eight-lane AU0 replay model and check its harness without building it."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from shutil import disk_usage
import subprocess

from stage_au0_parallel_picture import AVC, HERE, LIVE_STAGE, LIVE_SHA, TOP, digest, require, serial


RTL_STAGE_SHA = "a2a2b4ba1c6ad2b8d55eb06025de641fc2cb6c602cc91b99682bbb1f2edf9a32"
INCLUDE = HERE / "parallel_picture_replay.inc"
MODEL = "V" + TOP.stem


def driver(native):
    require(digest(LIVE_STAGE) == LIVE_SHA, "serial live stage identity changed")
    previous = json.loads(LIVE_STAGE.read_text())
    text = serial.serial_driver((native / "sony_native_row_pixels_tb.cpp").read_text())
    require(sha256(text.encode()).hexdigest() == previous["source_sha256"]["sony_au0_serial_picture_tb.cpp"],
            "serial source/parser and DDR scoreboard differ from the tested live driver")
    text = text.replace("Vsony_au0_serial_picture_tb", MODEL)
    return serial.change(text, '#include "serial_picture_replay.inc"', f'#include "{INCLUDE.name}"')


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("native", "staged", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--compiler", default="g++")
    parser.add_argument("--action", choices=("stage", "check"), default="stage")
    args = parser.parse_args()
    rtl_stage = args.staged / "sony-au0-parallel-retimed-stage.json"
    require(digest(rtl_stage) == RTL_STAGE_SHA, "expected source-pinned RTL stage")
    staged = json.loads(rtl_stage.read_text())
    build = json.loads((args.staged / "parallel-build-inputs.json").read_text())
    inputs = [Path(value) for value in build["source_paths"]]
    require(build["top"] == TOP.stem and len(inputs) == len(staged["source_sha256"]) and
            {path.name: digest(path) for path in inputs} == staged["source_sha256"] and
            digest(Path(build["lint_configuration"])) == "e41e5e01091680be50440106bc6d40a6eaa53610c32112d209d8e944d37b3245",
            "parallel elaboration files differ from the source-pinned stage")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    free = disk_usage(args.output.parent).free
    require(args.action != "check" or (memory >= 12 * 1024**2 + 512 * 1024 and free >= 8 * 1024**3 + 256 * 1024**2),
            "parallel model generation and harness syntax check need resource headroom")
    args.output.mkdir(mode=0o700)
    cpp = args.output / f"{TOP.stem}.cpp"
    cpp.write_text(driver(args.native))
    include = args.output / INCLUDE.name
    include.write_bytes(INCLUDE.read_bytes())
    result = {"schema": "hawkeye-sony-au0-parallel-retimed-replay-preflight-v1", "physical": False,
              "linked_or_run": False, "rtl_stage_sha256": RTL_STAGE_SHA,
              "cpp_source_sha256": digest(cpp), "driver_include_sha256": digest(include),
              "disk_free_before_bytes": free, "mem_available_before_kib": memory}
    if args.action == "check":
        helper = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
        tool = helper["resolve_tool"](args.verilator)
        env = helper["verilator_environment"](tool)
        obj = args.output / "obj"
        time = ["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e"]
        generate_time = args.output / "generate.resources"
        check_time = args.output / "syntax.resources"
        with (args.output / "generate.log").open("xb") as log:
            subprocess.run([*time, "-o", generate_time, tool, "--cc", "--exe", "--assert", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                            "--output-split", "10000", "--output-split-cfuncs", "1000", "--Mdir", obj, "--top-module", TOP.stem,
                            f"-I{build['include_directory']}", build["lint_configuration"], *inputs, cpp],
                           stdout=log, stderr=subprocess.STDOUT, env=env, check=True, timeout=90)
        verilator_include = Path(env["VERILATOR_ROOT"]) / "include"
        with (args.output / "syntax.log").open("xb") as log:
            subprocess.run([*time, "-o", check_time, args.compiler, "-fsyntax-only", "-std=c++17", f"-I{obj}",
                            f"-I{verilator_include}", f"-I{verilator_include / 'vltstd'}", cpp],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
        result.update(generated_model_source_bytes=sum(path.stat().st_size for path in obj.iterdir() if path.is_file()),
                      model_generation_resources=generate_time.read_text().strip(),
                      cpp_syntax_resources=check_time.read_text().strip(), cpp_syntax_passed=True,
                      top_header_sha256=digest(obj / f"{MODEL}.h"))
    (args.output / "sony-au0-parallel-retimed-replay-preflight.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{args.action} accepted the eight-lane replay harness", flush=True)


if __name__ == "__main__":
    main()
