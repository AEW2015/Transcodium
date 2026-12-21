#!/usr/bin/env python3
"""Stage a minimal same-base Arria 10 PR build probe in a new directory."""

import argparse
from pathlib import Path
import re
import shutil


PROJECT = "hawkeye_pr_probe"
REVISIONS = (PROJECT, "probe_a", "probe_b")
SOURCE = Path(__file__).resolve().parent


def rectangle(value):
    match = re.fullmatch(r"(\d+) (\d+) (\d+) (\d+)", value)
    if match is None:
        raise argparse.ArgumentTypeError("use 'x1 y1 x2 y2'")
    x1, y1, x2, y2 = map(int, match.groups())
    if x1 >= x2 or y1 >= y2:
        raise argparse.ArgumentTypeError("require x1 < x2 and y1 < y2")
    return x1, y1, x2, y2


def format_rectangle(bounds):
    x1, y1, x2, y2 = bounds
    return f"X{x1} Y{y1} X{x2} Y{y2}"


def prepare(project_dir, place, route, seed):
    project_dir.mkdir(parents=True, exist_ok=False)
    for filename in ("pr_probe.sv", "pr_probe.sdc"):
        shutil.copyfile(SOURCE / filename, project_dir / filename)
    (project_dir / f"{PROJECT}.qpf").write_text(
        "".join(f'PROJECT_REVISION = "{revision}"\n' for revision in REVISIONS),
        encoding="utf-8",
    )
    common = f'''set_global_assignment -name FAMILY "Arria 10"
set_global_assignment -name DEVICE 10AX048E4F29E3SG
set_global_assignment -name TOP_LEVEL_ENTITY hawkeye_pr_probe
set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files
set_global_assignment -name NUM_PARALLEL_PROCESSORS 2
set_global_assignment -name SEED {seed}
set_global_assignment -name SYSTEMVERILOG_FILE pr_probe.sv
set_location_assignment PIN_AA16 -to clk_125m
set_instance_assignment -name IO_STANDARD "1.8 V" -to clk_125m
set_instance_assignment -name VIRTUAL_PIN ON -to {{observed[*]}}
set_instance_assignment -name PARTITION probe_slot -to slot -entity {PROJECT}
set_instance_assignment -name PARTIAL_RECONFIGURATION_PARTITION ON -to slot -entity {PROJECT}
set_instance_assignment -name PLACE_REGION "{format_rectangle(place)}" -to slot
set_instance_assignment -name RESERVE_PLACE_REGION ON -to slot
set_instance_assignment -name CORE_ONLY_PLACE_REGION ON -to slot
set_instance_assignment -name ROUTE_REGION "{format_rectangle(route)}" -to slot
set_instance_assignment -name RESERVE_ROUTE_REGION OFF -to slot
set_global_assignment -name GENERATE_PR_RBF_FILE ON
set_global_assignment -name ON_CHIP_BITSTREAM_DECOMPRESSION OFF
'''
    base = f'''set_global_assignment -name REVISION_TYPE PR_BASE
set_instance_assignment -name EXPORT_PARTITION_SNAPSHOT_FINAL pr_static.qdb -to | -entity {PROJECT}
'''
    for revision in REVISIONS:
        assignments = base
        if revision != PROJECT:
            assignments = f'''set_global_assignment -name REVISION_TYPE PR_IMPL
set_instance_assignment -name QDB_FILE_PARTITION pr_static.qdb -to | -entity {PROJECT}
set_instance_assignment -name ENTITY_REBINDING persona_{revision[-1]} -to slot -entity {PROJECT}
'''
        (project_dir / f"{revision}.qsf").write_text(
            common + assignments + "set_global_assignment -name SDC_FILE pr_probe.sdc\n",
            encoding="utf-8",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--place", type=rectangle, required=True)
    parser.add_argument("--route", type=rectangle, required=True)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    x1, y1, x2, y2 = args.place
    rx1, ry1, rx2, ry2 = args.route
    if not (rx1 <= x1 and ry1 <= y1 and x2 <= rx2 and y2 <= ry2):
        parser.error("the routing region must contain the placement region")
    if args.seed < 1:
        parser.error("the seed must be positive")
    prepare(args.project_dir, args.place, args.route, args.seed)


if __name__ == "__main__":
    main()
