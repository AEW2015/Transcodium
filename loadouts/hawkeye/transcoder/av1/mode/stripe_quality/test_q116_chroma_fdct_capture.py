#!/usr/bin/env python3
"""Compare the exact f49 transform and its registered chroma capture derivative."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path
import shutil
import subprocess

from stage_q116_chroma_fdct_capture import BASE, CORE, FOLDER, WRAPPER, digest, sources


HERE = Path(__file__).resolve().parent
HAWKEYE = HERE.parents[3]
TOP = "q116_chroma_fdct_capture_tb"
QUANTIZE = FOLDER / "av1_transform_quantize.sv"
DEPENDENCIES = tuple(FOLDER / name for name in (
    "av1_dct_line.sv", "av1_dct_schedule.svh", "av1_qcoeff_square.sv", "av1_qcoeff_tables.svh",
))


def run(fit, output, verilator):
    overlay = sources(fit)
    preparation = (fit / "preparation.json").read_bytes()
    files = json.loads(preparation)["direct_files"]
    names = (*overlay, QUANTIZE, *DEPENDENCIES)
    control = {name: (fit / name).read_bytes() for name in names}
    if any(digest(payload) != files[str(name)] for name, payload in control.items()):
        raise ValueError("transform miter inputs differ from exact f49 preparation")
    output.mkdir(mode=0o700)
    for name, payload in {**control, **overlay}.items():
        (output / name.name).write_bytes(payload)
    modules = (CORE, WRAPPER, QUANTIZE)
    for name in modules:
        control_rtl = control[name].decode()
        for module in modules:
            control_rtl = control_rtl.replace(module.stem, f"{module.stem}_control")
        (output / f"{name.stem}_control.sv").write_text(control_rtl)

    env = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    tool = Path(shutil.which(verilator) or verilator).absolute()
    sources_for_build = [output / name.name for name in (*modules, *DEPENDENCIES) if name.suffix == ".sv"]
    sources_for_build += [output / f"{name.stem}_control.sv" for name in modules]
    testbench = HERE / f"{TOP}.sv"
    log = output / "build.log"
    with log.open("w") as stream:
        build = subprocess.run([
            "/usr/bin/time", "-f", "%M %e", "-o", output / "build-resources.txt",
            tool, "--binary", "--timing", "--assert", "-Wall", "-j", "1", "-O0", f"-I{output}",
            "-Wno-DECLFILENAME", "-Wno-TIMESCALEMOD", "-Wno-CMPCONST",
            "--top-module", TOP, "--Mdir", output / "obj", *sources_for_build, testbench,
        ], env=env(tool), stdout=stream, stderr=subprocess.STDOUT)
    if build.returncode:
        raise SystemExit(log.read_text())
    sim = subprocess.run([output / f"obj/V{TOP}"], cwd=output, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    (output / "run.log").write_text(sim.stdout)
    if sim.returncode or "Q116_CAPTURE_PASS staged-last reset and exact recovery" not in sim.stdout:
        raise SystemExit(sim.stdout)
    profiles = {}
    for mode, label in ((0, "ready"), (1, "stalled")):
        counts, = (list(map(int, line.split()[2:])) for line in sim.stdout.splitlines()
                   if line.startswith(f"Q116_CAPTURE {mode} "))
        blocks = [list(map(int, line.split()[2:])) for line in sim.stdout.splitlines()
                  if line.startswith(f"Q116_CAPTURE_BLOCK {mode} ")]
        if len(blocks) != 4 or counts[0] != 256:
            raise ValueError("missing exact four-block transform and stall counters")
        profiles[label] = {
            "coefficient_groups_compared": counts[0], "control_input_stalls": counts[1],
            "candidate_input_stalls": counts[2], "control_output_stalls": counts[3],
            "candidate_output_stalls": counts[4],
            "output_block_end_cycles": [{"block": block, "control": old, "candidate": new, "delta": new-old}
                                        for block, old, new in blocks],
        }
    memory, elapsed = (output / "build-resources.txt").read_text().split()
    report = {"scope": "Exact f49 SIZE16 FDCT, live quantization and signed chroma capture differential",
              "base_id": BASE, "physical_hardware": False, "fit_preparation_sha256": digest(preparation),
              "parent_source_sha256": {str(name): digest(data) for name, data in control.items()},
              "candidate_source_sha256": {str(name): digest(data) for name, data in overlay.items()},
              "testbench_sha256": digest(testbench.read_bytes()), "test_recipe_sha256": digest(Path(__file__).read_bytes()),
              "aborted_staged_final_group_without_output": True, "profiles": profiles,
              "build_resources": {"workers": 1, "maximum_rss_kib": int(memory), "elapsed_seconds": float(elapsed)}}
    payload = json.dumps(report, indent=2) + "\n"
    (output / "result.json").write_text(payload)
    print(payload, end="")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fit_project", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    run(args.fit_project, args.output, args.verilator)
