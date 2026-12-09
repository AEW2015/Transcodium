#!/usr/bin/env python3
"""Differential chroma map-to-first edge proof using the sealed chroma fixture."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
from shutil import disk_usage
import subprocess
import sys

from stage_chroma_first_level import BASE, BASE_SHA, HERE, OWNER, change, owner

sys.path.insert(0, str(HERE.parent / "chroma_sign_first"))
from test_chroma_sign_first import CHAIN, OLD_BENCH, WRAPPER, driver, make_vectors, wrapper


TOP = "chroma_first_level_tb"


def digest(body):
    return sha256(body).hexdigest()


def driver_source():
    text = driver(OLD_BENCH.read_text()).replace("chroma_sign_first_tb", TOP).replace("CHROMA_SIGN_FIRST_PASS", "CHROMA_FIRST_LEVEL_PASS")
    text = change(text, "unsigned repeated_regular_contexts = 0, invalid_signed_results = 0;",
                  "unsigned repeated_regular_contexts = 0, invalid_signed_results = 0, first_level_starts = 0;")
    text = change(text, "    uint64_t previous_sign = 0;", "    uint64_t map_completion = 0;")
    text = change(text, """            if (previous_sign && !dut.turnover_enabled && !stalls) {
                check(cycle - previous_sign == 3, "sealed control did not keep its three-edge SIGN gap");
                ++counts.sign_serial_gaps;
            }
""", "")
    text = change(text, "            for (unsigned hold = 0; hold <= gaps; ++hold) {", """            if (map_completion) {
                check(cycle - map_completion == (dut.turnover_enabled ? 1 : 2), "first chroma command crossed an unexpected number of edges");
                ++counts.first_level_starts;
            }
            for (unsigned hold = 0; hold <= gaps; ++hold) {""")
    text = change(text, "(dut.turnover_enabled && after_sign));\n        previous_sign = after_sign ? cycle : 0;", """after_sign);
        const bool significance_or_last = bin.mode == 0 && ((bin.context >= 149 && bin.context <= 165) ||
                                                           (bin.context >= 210 && bin.context <= 226));
        map_completion = !accepted_error && !continuation && significance_or_last ? cycle : 0;""")
    text = change(text, "            if (dut.turnover_enabled) {\n                if (admit) ++counts.sign_turnovers;\n                else ++counts.sign_fallbacks;\n            }",
                  "            if (admit) ++counts.sign_turnovers;\n            else ++counts.sign_fallbacks;")
    return change(text, '<< " invalid_signed_results=" << counts.invalid_signed_results << " cycles=" << cycle',
                  '<< " invalid_signed_results=" << counts.invalid_signed_results << " first_level_starts=" << counts.first_level_starts\n'
                  '              << " cycles=" << cycle')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("owner", type=Path)
    parser.add_argument("chain", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    baseline = json.loads(BASE.read_bytes())["source_sha256"]
    original, chain = args.owner.read_bytes(), args.chain.read_bytes()
    if digest(BASE.read_bytes()) != BASE_SHA or digest(chain) != baseline[CHAIN]:
        raise ValueError("directed first-level sources differ from the sealed chroma native control")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    if disk_usage(args.output.parent).free < 8 * 1024**3 + 64 * 1024**2 or memory < 12 * 1024**2 + 512 * 1024:
        raise ValueError("directed first-level compile needs resource headroom")
    args.output.mkdir(mode=0o700)
    inputs = {OWNER: owner(original), CHAIN: chain,
              "avc_cabac_chroma420_residual_control.sv": change(original.decode(), "module avc_cabac_chroma420_residual (",
                                                                "module avc_cabac_chroma420_residual_control (").encode(),
              f"{TOP}.sv": wrapper(WRAPPER.read_text()).replace("chroma_sign_first_tb", TOP).encode(),
              f"{TOP}.cpp": driver_source().encode()}
    for name, body in inputs.items():
        (args.output / name).write_bytes(body)
    vectors = args.output / "chroma-vectors.txt"
    expected = make_vectors(vectors)
    tools = run_path(str(HERE.parents[4] / "tests/hevc-native-replay/replay.py"))
    verilator = tools["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", obj,
                        "--top-module", TOP, *(args.output / name for name in inputs)], env=tools["verilator_environment"](verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=100)
    print("Chroma first-level directed C++ linked", flush=True)
    observations = {}
    for enabled in (0, 1):
        for stalls in (0, 3):
            line = subprocess.check_output([obj / f"V{TOP}", vectors, str(stalls), str(enabled)], text=True, timeout=30)
            values = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
            if (not line.startswith("CHROMA_FIRST_LEVEL_PASS") or
                    any(values[name] != expected[name] for name in expected if name != "map_successors") or
                    values["map_turnovers"] + values["map_fallbacks"] != expected["map_successors"] or
                    values["sign_turnovers"] + values["sign_fallbacks"] != expected["sign_successors"] or
                    values["first_level_starts"] <= 0):
                raise ValueError(f"directed chroma first-level transcript differs: {line.strip()}")
            observations[f"enabled_{enabled}_stalls_{stalls}"] = values
            print(line.strip(), flush=True)
    for stalls in (0, 3):
        control, candidate = (observations[f"enabled_{mode}_stalls_{stalls}"] for mode in (0, 1))
        if not control["cycles"] - candidate["cycles"] == control["first_level_starts"] == candidate["first_level_starts"]:
            raise ValueError("directed map admission did not save exactly one edge per first level")
    result = {"schema": "hawkeye-sony-chroma-first-level-directed-v1", "physical": False, "control_sha256": BASE_SHA,
              "source_sha256": {name: digest(body) for name, body in inputs.items()}, "vectors_sha256": digest(vectors.read_bytes()),
              "observations": observations, "build_resources": resources.read_text().strip()}
    (args.output / "sony-au0-chroma-first-level-directed.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
