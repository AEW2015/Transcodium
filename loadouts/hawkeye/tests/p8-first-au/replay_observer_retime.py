#!/usr/bin/env python3
"""Compare the passive P8 observer retime against the original first-invalid model."""
from argparse import ArgumentParser
import json
from pathlib import Path
import re

from compare import FIXTURE_SHA256, HERE, INVALID_PROFILE, compare_model, decode, pinned_fixture, require
from replay import PIO_SOURCE, PROJECT, RECIPE_DIRECTORY, SOURCE_NAMES, digest, subprocess_log, verilator_tool

PROFILE = INVALID_PROFILE + "-observer-retime"
BASES = {
    INVALID_PROFILE: "b54c3235cb542eeea7b038c1ca6f6ef6c361f7be1ae989105016b250630ac747",
    PROFILE: "063fae57a55c726e15704c2df11c82cfd2b2441d90843fdbc17094a37ba779d5",
}
PIO_NAMES = (SOURCE_NAMES[0], PIO_SOURCE[0], *SOURCE_NAMES[1:], *PIO_SOURCE[1:])
CASES = {
    "adjacent": ("back_to_back_tb", "back_to_back_tb.sv"),
    "mask": ("mask_order_tb", "mask_order_tb.sv"),
    "legacy": ("p8_trace_tb", "first_invalid_tb.sv"),
    "pio": ("p8_pio_observer_tb", "p8_pio_observer_tb.sv"),
}


def verified_project(project, recipes, profile):
    manifest_path = recipes / profile / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    identity = BASES[profile]
    require(manifest["base_id"] == identity and manifest["project"] == PROJECT and
            manifest["boot_persona_id"] == 8, "the recipe does not identify the fixed P8 image")
    require((project / f"{PROJECT}.qpf").is_file() and (project / f"{PROJECT}.qsf").is_file(),
            "use the materialized Quartus project")
    names = (*PIO_NAMES, f"{PROJECT}.sv")
    pins = {name: digest(project / name) for name in names}
    require(all(manifest["source_files"][name] == value for name, value in pins.items()),
            "prepared source does not match its recipe")
    require(identity in (project / f"{PROJECT}.sv").read_text(), "literal top identity differs")
    return {"base_id": identity, "recipe_sha256": digest(manifest_path), "simulated_sources_sha256": pins}


def run_case(project, output, payload, tool, env, jobs, case, stages):
    output.mkdir(parents=True)
    obj = output / "obj"
    top, name = CASES[case]
    source = HERE / "rtl" / name
    sources = SOURCE_NAMES
    switches, simulation_args = [], []
    if case == "adjacent":
        switches.append(f"-GOBSERVER_STAGES={stages}")
    elif case == "legacy":
        text = source.read_text()
        anchor = '        if (bresp != 0 || bid != 7\'h7f) $fatal(1, "unexpected host BRESP");'
        require(text.count(anchor) == 1, "legacy trace scoreboard anchor changed")
        source = output / name
        source.write_text(text.replace(anchor, anchor + "\n        repeat (3) @(negedge clk);"))
        (output / "fixture.hex").write_text("".join(f"{byte:02x}\n" for byte in payload))
    elif case == "pio":
        sources = PIO_NAMES
        words = output / "fixture.words"
        words.write_text("".join(f"{int.from_bytes(payload[at:at + 4], 'little'):08x}\n"
                                 for at in range(0, len(payload), 4)))
        simulation_args.append(f"+input={words}")
    command = [str(tool), "--binary", "--timing", "--assert", "--top-module", top, "-Wno-fatal",
               "-j", str(jobs), "--Mdir", str(obj), *switches, str(HERE / "rtl/vjtag_stub.sv"),
               *(str(project / path) for path in sources), str(source)]
    subprocess_log(command, output / "build.log", output, env)
    transcript = output / "replay.log"
    subprocess_log([str(obj / f"V{top}"), *simulation_args], transcript, output, env)
    return transcript


def lines(path, prefix):
    return [line for line in path.read_text().splitlines() if line.startswith(prefix)]


def score(runs, payload):
    control, candidate = runs
    before, after = [lines(run["adjacent"], "OBSERVER_EVENT") for run in runs]
    fences = lines(control["adjacent"], "FUNCTIONAL_FENCE")
    require(len(fences) == 2 and fences == lines(candidate["adjacent"], "FUNCTIONAL_FENCE"),
            "functional B fence cycles or response metadata changed")
    require(len(before) == len(after) == 2, "expected two adjacent observer events")
    for origin, delayed in zip(before, after, strict=True):
        cycle = int(re.search(r"cycle=(\d+)", origin)[1])
        require(delayed == origin.replace(f"cycle={cycle}", f"cycle={cycle+2}"), "observer tuple changed")
    mask = lines(control["mask"], "P8_MASK_ORDER")
    require(len(mask) == 51 and mask == lines(candidate["mask"], "P8_MASK_ORDER"),
            "adjacent first-fault mask or metadata changed")
    pio = lines(control["pio"], "PIO_OBSERVER_")
    require(len(pio) == 4 and pio == lines(candidate["pio"], "PIO_OBSERVER_"), "integrated PIO behavior changed")
    require(all("P8_PIO_OBSERVER_PASS" in run["pio"].read_text().splitlines() for run in runs),
            "integrated PIO model is incomplete")
    before, after = [run["legacy"].read_text() for run in runs]
    old, new = [compare_model(log, payload, INVALID_PROFILE) for log in (before, after)]
    require(new == old and new["legacy_csr_words"] == 672 and decode(before) == decode(after),
            "stored or scratch trace outputs changed")
    return {"legacy_trace_words_exact": 672, "mask_order_csr_words_exact": 50,
            "mask_order_outcome": mask[-1], "pio_cases_exact": pio, "functional_fences": fences,
            "added_observer_cycles": 2}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="prepared first-invalid project")
    parser.add_argument("candidate", type=Path, help="prepared first-invalid observer-retime project")
    parser.add_argument("output", type=Path, help="fresh output directory")
    parser.add_argument("--recipes", type=Path, default=RECIPE_DIRECTORY)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    try:
        projects = [path.resolve() for path in (args.control, args.candidate)]
        pins = [verified_project(project, args.recipes, profile)
                for project, profile in zip(projects, BASES, strict=True)]
        tool, env = verilator_tool(args.verilator)
        payload = pinned_fixture()
        output = args.output.resolve()
        output.mkdir(parents=True)
        runs = [{case: run_case(project, output / name / case, payload, tool, env, args.jobs, case, stages)
                 for case in CASES} for project, name, stages in zip(projects, ("control", "candidate"), (0, 2))]
        result = score(runs, payload)
        result.update(scope="Verilator observer and fence equivalence on synthetic data", inputs=pins,
                      fixture_sha256=FIXTURE_SHA256, routed_timing_measured=False,
                      transcript_sha256=[{case: digest(path) for case, path in run.items()} for run in runs])
        receipt = output / "result.json"
        receipt.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(receipt)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
