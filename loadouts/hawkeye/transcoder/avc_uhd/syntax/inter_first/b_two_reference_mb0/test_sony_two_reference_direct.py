#!/usr/bin/env python3
"""Exercise native AU4/AU5 first-row Direct using the pinned AU3 P motion records."""

import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess

from probe_sony_two_reference_mb0 import HERE, REPORT, audit


RTL = HERE / "avc_uhd_b_first_row_direct.sv"
TB = HERE / "first_row_direct_tb.cpp"


def pack(values):
    return sum((value & 65535) << (16 * index) for index, value in enumerate(values))


def vectors(path, source):
    observed = []
    with path.open("x") as output:
        for picture in source["pictures"]:
            au = picture["native_au"]
            direct = picture["first_direct"]
            mb = direct["address"]
            result, = {(cell[0], cell[2], cell[3], cell[4], cell[5]) for cell in direct["result_motion_grid"]}
            list_id, result_idx, _, x, y = result
            selected, = [item for item in direct["spatial_neighbors"] if item[:2] == [list_id, 0]]
            audit.require(len(direct["result_motion_grid"]) == 16 and result_idx == 0 and mb < 240 and selected[2] == 0 and
                          all(item[2] < 0 for item in direct["spatial_neighbors"] if item != selected),
                          f"native AU{au} first Direct needs a different spatial predictor")
            col = direct["colocated_records"]
            audit.require([item[0] for item in col] == list(range(4)) and
                          all(item[1] == 65539 and item[2] == item[7] == 0 and item[11] < 0 for item in col) and
                          len({(item[2], item[3], item[7]) for item in col}) == 1 and (x or y),
                          f"native AU{au} first Direct needs more than the co-located AU3 list-0 record")
            intra, whole, long_term = col[0][2], col[0][3], col[0][7]
            west = selected[3:]
            ref0 = sum((item[8] == 0) << index for index, item in enumerate(col))
            print(au, mb, list_id, *west, intra, long_term, whole, ref0,
                  pack([item[9] for item in col]), pack([item[10] for item in col]), x, y, file=output)
            observed.append({"native_au": au, "address": mb, "reference_list": list_id, "left_predictor_qpel": west,
                             "original_direct_qpel": [x, y], "colocated_reference_au": 3, "colocated_records": col,
                             "directed_controls": 2})
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(mode=0o700, parents=True)
    oracle = HERE / REPORT
    audit.require(audit.digest(oracle) == audit.digest(args.oracle / REPORT), "sealed actual AU3 co-located inputs changed")
    stimulus = work / "native-direct-vectors.txt"
    observations = vectors(stimulus, json.loads(oracle.read_text()))
    verilator = Path(shutil.which(args.verilator) or args.verilator).resolve()
    hawkeye = HERE.parents[4]
    env = runpy.run_path(str(hawkeye / "tests/hevc-native-replay/replay.py"))["verilator_environment"]
    with (work / "build.log").open("wb") as output:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-j", "1", "--Mdir", work / "obj", "--top-module", RTL.stem,
                        RTL, TB], env=env(verilator), stdout=output, stderr=subprocess.STDOUT, check=True, timeout=180)
    log = work / "direct.log"
    with log.open("wb") as output:
        subprocess.run([work / "obj" / f"V{RTL.stem}", stimulus], stdout=output, stderr=subprocess.STDOUT, check=True, timeout=30)
    expected = "".join(f"DIRECT {item['native_au']} {item['address']} {item['reference_list']} "
                       f"{item['original_direct_qpel'][0]} {item['original_direct_qpel'][1]} {item['directed_controls']}\n" for item in observations)
    audit.require(log.read_text() == expected, "native first-row Direct transcript differs")
    record = work / "sony-b-au4-au5-first-row-direct.json"
    record.write_text(json.dumps({"physical_hardware": False, "native_cabac_replay": False,
                                  "source_audit_sha256": audit.digest(oracle), "rtl_sha256": audit.digest(RTL),
                                  "testbench_sha256": audit.digest(TB), "vectors_sha256": audit.digest(stimulus),
                                  "verilator_log_sha256": audit.digest(log), "directed_observations": observations}, indent=2) + "\n")
    print(record)


if __name__ == "__main__":
    main()
