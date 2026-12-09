#!/usr/bin/env python3
"""Exhaustively compare the standalone shared DC/AC map successor cut."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
from runpy import run_path
import subprocess

from stage_map_turnover import scoreboard, shared_map


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
RESIDUAL = AVC / "residual"
DC = "avc_cabac_i16_dc_map"
AC = "avc_cabac_i16_ac_map"
BENCH = "i16_dc_map_tb.cpp"
RESULT = "sony-au0-i16-map-turnover-directed.json"
BASE = HERE.parent / "level_turnover/sony-au0-level-turnover-vcl4.json"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def replay(args):
    dc, ac, original_test = (RESIDUAL / name for name in (f"{DC}.sv", f"{AC}.sv", BENCH))
    checked_dc, checked_ac = (json.loads((RESIDUAL / name).read_text()) for name in ("i16-dc-map.json", "i16-ac-map.json"))
    base = json.loads(BASE.read_text())
    require(base["slice_cycles"] == 8467741 and digest(dc) == checked_dc["rtl_sha256"] ==
            checked_ac["shared_map_sha256"] == base["source_sha256"][dc.name] and
            digest(ac) == checked_ac["rtl_sha256"] == base["source_sha256"][ac.name], "sealed map worker sources changed")
    require(digest(original_test) == checked_dc["testbench_sha256"] == checked_ac["testbench_sha256"],
            "sealed map scoreboard changed")
    args.output.mkdir(mode=0o700)
    staged, test = (args.output / name for name in (dc.name, original_test.name))
    staged.write_text(shared_map(dc.read_text()))
    test.write_text(scoreboard(original_test.read_text()))
    helpers = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    env = helpers["verilator_environment"](verilator)
    response = {}
    for name, top, control in (("dc", DC, checked_dc), ("ac", AC, checked_ac)):
        out = args.output / name
        out.mkdir(mode=0o700)
        flags = () if name == "dc" else ("-CFLAGS", "-DI16_AC_TEST", ac)
        with (out / "build.log").open("xb") as log:
            subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--top-module", top,
                            "--Mdir", out / "obj", *flags, staged, test],
                           env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
        response[name] = []
        for stalls in (0, 3):
            run = subprocess.check_output([out / "obj" / f"V{top}", str(stalls)], text=True, timeout=60)
            values = {key: int(number) for key, number in re.findall(r"(\w+)=(\d+)", run)}
            expected = next(row for row in control["observations"] if row["max_stall_cycles"] == stalls)
            require(run.startswith(f"AVC_I16_{name.upper()}_MAP_PASS") and values["masks"] == expected["coefficient_masks"] and
                    values["cbf_cases"] == expected["neighbour_cbf_cases"] and values["errors"] == expected["cabac_reply_error_positions"] and
                    values["compared_bins"] == expected["regular_bins_compared"] and values["stalls"] == stalls and
                    values["same_edge"] > 0 and bool(values["stalled_successor"]) == bool(stalls),
                    f"{name} turnover coverage differs from its sealed control or did not exercise the requested paths")
            (out / f"stalls-{stalls}.log").write_text(run)
            response[name].append(values)
            print(run.strip(), flush=True)
        require(sum(response[name][0][k] for k in ("same_edge", "stalled_successor")) ==
                sum(response[name][1][k] for k in ("same_edge", "stalled_successor")),
                "stall schedule modified the successor sequence")
    return {"schema": "hawkeye-avc-i16-map-turnover-directed-v1", "physical": False, "joined_native_slice": False,
            "control_native_receipt_sha256": digest(BASE), "control_dc_sha256": digest(dc), "control_ac_sha256": digest(ac),
            "control_scoreboard_sha256": digest(original_test), "derived_map_sha256": digest(staged),
            "derived_scoreboard_sha256": digest(test), "results": response}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    options = parser.parse_args()
    result = replay(options)
    (options.output / RESULT).write_text(json.dumps(result, indent=2) + "\n")
