#!/usr/bin/env python3
"""Compare the frozen row reader with a same-cycle synchronous row memory."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess

from replay import RECIPES, P8_VARIANTS, ROW_PIN, checked, digest, explicit_ram_model, helper, identity


HERE = Path(__file__).resolve().parent
MODULE = "hevc_uhd_cu_reader_pack4"
MODES = ("clean", "rresp", "rlast", "descriptor", "reset-cancel")


def compare(verilator, baseline, candidate, output, ram_models):
    output.mkdir()
    case = checked(HERE / "rtl/reader_tb.cpp", "3276d78fb61d75e0e596ac89b3bc7953267b8dedbe3f20d9884d2cadd2234574")
    record = {}
    for variant, source in (("baseline", baseline), ("row_memory", candidate)):
        work = output / variant
        work.mkdir()
        models = [] if variant == "baseline" else ram_models
        build = [str(verilator), "--cc", "--exe", "--build", "--assert", "-j", "1", "-Wno-fatal",
                 "--top-module", MODULE, "--Mdir", str(work / "obj"), str(source), *map(str, models), str(case)]
        helper.run_logged(build, work, work / "compile.log", helper.verilator_environment(verilator))
        app = work / "obj" / f"V{MODULE}"
        record[variant] = {"source_sha256": digest(source), "binary_sha256": digest(app), "cases": {}}
        for mode in MODES:
            helper.run_logged([str(app), mode, mode], work, work / f"{mode}.log")
            text = (work / f"{mode}.log").read_text()
            if not text.startswith(f"RASTER_PASS mode={mode} "):
                raise ValueError(f"{variant}/{mode} did not produce a full pass marker")
            record[variant]["cases"][mode] = {
                "counts": {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", text)},
                "sample_words_sha256": digest(work / f"{mode}.words"),
                "ar_addresses_sha256": digest(work / f"{mode}.ar"),
                "cycle_event_trace_sha256": digest(work / f"{mode}.events"),
            }
    if record["baseline"]["cases"] != record["row_memory"]["cases"]:
        raise ValueError("the RTL candidate changed an externally visible cycle or accepted value")
    result = {"scope": "Directed baseline/candidate reader test with independent synthetic I420 sample oracle",
              "verilator": subprocess.check_output([verilator, "--version"], text=True).strip(),
              "testbench_sha256": digest(case), "identical_cycle_trace": True, **record}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"P8_P9_ROW_MEMORY_MATCHED {digest(output / 'result.json')}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=P8_VARIANTS)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    prefix = "hevc-avc-1080p-native-duplex-"
    relative = f"codec-rtl/{MODULE}.sv"
    baseline = checked(RECIPES / (prefix + "row-register") / relative, ROW_PIN)
    candidate = checked(RECIPES / (prefix + args.variant) / relative, identity("avc", args.variant)[1])
    compare(helper.resolve_tool(args.verilator), baseline, candidate, args.output.resolve(),
            explicit_ram_model(args.variant))
