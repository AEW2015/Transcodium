"""Measure arbitration for mixed transport formats sharing one byte-wide output."""

import argparse
from collections import defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile

from benchmark import MODES, mapped_area, model_version
from test import HERE, build_model, verilator_command


TOP = "shared_stream_bank"
SOURCES = ("stream_framer.sv", "packet_arbiter.sv", f"{TOP}.sv")
PACKETS_PER_LANE = 52
CLOCKS = (100, 200)


def quantiles(values):
    values = sorted(values)
    return {**{f"p{percent}": values[math.ceil(len(values) * percent / 100) - 1]
               for percent in (50, 95, 99)}, "max": values[-1]}


def simulate(args, directory):
    directory.mkdir()
    executable = build_model(args, TOP, [*(HERE / name for name in SOURCES), HERE / f"{TOP}_tb.cpp"], directory)
    text = subprocess.check_output([str(executable)], text=True)
    packets = defaultdict(list)
    results = []
    for kind, raw_streams, raw_stalls, raw_period, *values in csv.reader(io.StringIO(text)):
        streams, stalls, period = map(int, (raw_streams, raw_stalls, raw_period))
        key = (streams, stalls, period)
        if kind == "packet":
            lane, index, mode, size, accepted, first, last, release = map(int, values)
            packets[key].append({"lane": lane, "index": index, "mode": mode, "bytes": size,
                                 "accepted": accepted, "first": first, "last": last, "release": release})
            continue
        if kind != "summary":
            raise ValueError(f"unexpected testbench record {kind}")
        cycles, count, size, backpressure, idle = map(int, values)
        timeline = packets.pop(key)
        if (count != PACKETS_PER_LANE * streams or count != len(timeline)
                or size != sum(packet["bytes"] for packet in timeline)):
            raise ValueError("shared egress packet or byte count mismatch")
        lane_rows = []
        for lane in range(streams):
            rows = [packet for packet in timeline if packet["lane"] == lane]
            if [row["index"] for row in rows] != list(range(PACKETS_PER_LANE)):
                raise ValueError(f"lane {lane} dropped or reordered packets")
            if {row["mode"] for row in rows} != set(range(len(MODES))):
                raise ValueError(f"lane {lane} missed a transport format")
            lane_bytes = sum(row["bytes"] for row in rows)
            lane_rows.append({"lane": lane, "exact_packets": len(rows), "bytes": lane_bytes,
                              "elapsed_bytes_per_cycle": round(lane_bytes / cycles, 6),
                              "descriptor_wait_cycles": quantiles(row["accepted"] - row["release"] for row in rows),
                              "grant_wait_cycles": quantiles(row["first"] - row["accepted"] for row in rows),
                              "delivery_cycles": quantiles(row["last"] - row["release"] + 1 for row in rows),
                              "deadline_misses": sum(row["last"] >= row["release"] + period for row in rows)
                              if period else None})
        results.append({"streams": streams, "seeded_stalls": bool(stalls),
                        "packet_release_period_cycles": period or None,
                        "cycles_including_drain": cycles, "exact_packets": count, "exact_bytes": size,
                        "egress_backpressure_cycles": backpressure, "ready_idle_cycles": idle,
                        "aggregate_bytes_per_cycle": round(size / cycles, 6),
                        "aggregate_mbps_at_assumed_clock": {clock: round(8 * size * clock / cycles, 3)
                                                             for clock in CLOCKS}, "lanes": lane_rows})
    if packets or len(results) != 12:
        raise ValueError("incomplete shared egress measurement grid")
    return results


def synthesize(args, directory, top, lanes):
    directory.mkdir()
    for name in SOURCES:
        shutil.copyfile(HERE / name, directory / name)
    flow = ("read_verilog -sv " + " ".join(SOURCES) + "\n"
            f"hierarchy -check -top {top} -chparam LANES {lanes}\n"
            f"synth -flatten -noabc -top {top}\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    return {"module": top, "lanes": lanes,
            "lut4": mapped_area(directory / "lut4.json", top),
            "lut6": mapped_area(directory / "lut6.json", top)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-shared-egress-") as temp:
        directory = Path(temp)
        report = {"schema_version": 1, "boundary": "round-robin packet grants, one byte-wide output",
                  "simulation": simulate(args, directory / "sim"), "formats": MODES,
                  "tools": {"verilator": model_version(verilator_command(args, "--version")),
                            "yosys": model_version([args.yosys, "-V"])},
                  "clock_scenarios_mhz": CLOCKS,
                  "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                    for name in (*SOURCES, f"{TOP}_tb.cpp", "packet_vectors.hpp", "shared_benchmark.py")}}
        report["generic_synthesis"] = [synthesize(args, directory / f"{top}-{lanes}", top, lanes)
                                       for top in ("packet_arbiter", TOP) for lanes in (1, 2, 4)]
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{sum(case['exact_packets'] for case in report['simulation'])} exact packets in 12 cases")


if __name__ == "__main__":
    main()
