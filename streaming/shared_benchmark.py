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
RAW_WIDTH, RAW_HEIGHT, RAW_FRAMES, RAW_PACKET_COUNT = 1920, 1080, 4, 5400
RAW_CLOCK_HZ = 200_000_000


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
    return executable, results


def raw_raster(executable):
    text = subprocess.check_output([str(executable), "hd"], text=True)
    pending = defaultdict(list)
    results = []
    bytes_per_frame = RAW_WIDTH * RAW_HEIGHT * 5 // 2 + 20 * RAW_PACKET_COUNT
    for kind, raw_streams, raw_stalls, raw_period, *fields in csv.reader(io.StringIO(text)):
        streams, stalls, period = map(int, (raw_streams, raw_stalls, raw_period))
        if stalls != 1:
            raise ValueError("raw raster sweep requires the declared periodic egress stalls")
        if kind == "raw_frame":
            fps, lane, frame, size, completed, release, maximum_packet = map(int, fields)
            if size != bytes_per_frame:
                raise ValueError("wrong ST 2110-20 RTP bytes per raster")
            pending[streams, period].append({"fps": fps, "lane": lane, "frame": frame,
                "rtp_bytes": size, "completed_cycle": completed, "release_cycle": release,
                "latency_cycles": completed - release + 1, "max_packet_cycles": maximum_packet})
            continue
        if kind != "raw_summary":
            raise ValueError("unknown raw benchmark record")
        cycles, packets, size, backpressure, idle = map(int, fields)
        frames = pending.pop((streams, period))
        frame_count = RAW_FRAMES * streams
        if len(frames) != frame_count or packets != frame_count * RAW_PACKET_COUNT or size != frame_count * bytes_per_frame:
            raise ValueError("wrong ST 2110-20 frame or packet count")
        fps = frames[0]["fps"]
        if period != RAW_CLOCK_HZ // fps:
            raise ValueError("raw symbol release timing differs from the selected clock")
        lanes = []
        for lane in range(streams):
            rows = [row for row in frames if row["lane"] == lane]
            if [row["frame"] for row in rows] != list(range(RAW_FRAMES)) or any(row["fps"] != fps for row in rows):
                raise ValueError("raw stream reordered or omitted pictures")
            first, last = rows[0]["completed_cycle"], rows[-1]["completed_cycle"]
            lanes.append({"lane": lane, "frames": rows,
                          "delivered_fps_at_assumed_200mhz": round((len(rows) - 1) * RAW_CLOCK_HZ / (last - first), 5),
                          "deadline_misses": sum(row["latency_cycles"] > period for row in rows),
                          "max_latency_cycles": max(row["latency_cycles"] for row in rows),
                          "exact_visible_component_samples": RAW_WIDTH * RAW_HEIGHT * 2 * len(rows),
                          "mismatches": 0})
        results.append({"streams": streams, "offered_fps_per_lane": fps, "release_period_cycles": period,
                        "elapsed_cycles_including_drain": cycles, "exact_packets": packets, "exact_rtp_bytes": size,
                        "egress_backpressure_cycles": backpressure, "ready_idle_cycles": idle, "lanes": lanes})
    if pending or len(results) != 6:
        raise ValueError("incomplete full-HD shared-egress measurement grid")
    return {"size": [RAW_WIDTH, RAW_HEIGHT], "assumed_clock_hz": RAW_CLOCK_HZ,
            "offered_fps_per_lane": [30, 60], "egress_stall_pattern": "one unavailable cycle in thirteen",
            "raster_layout": "10-bit YCbCr 4:2:2, five RTP packets per scanline", "runs": results}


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
    parser.add_argument("--raw-full-hd", action="store_true", help="also benchmark paced full-HD ST 2110-20")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-shared-egress-") as temp:
        directory = Path(temp)
        executable, simulation = simulate(args, directory / "sim")
        report = {"schema_version": 1, "boundary": "round-robin packet grants, one byte-wide output",
                  "simulation": simulation, "formats": MODES,
                  "tools": {"verilator": model_version(verilator_command(args, "--version")),
                            "yosys": model_version([args.yosys, "-V"])},
                  "clock_scenarios_mhz": CLOCKS,
                  "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                    for name in (*SOURCES, f"{TOP}_tb.cpp", "packet_vectors.hpp", "shared_benchmark.py")}}
        if args.raw_full_hd:
            report["raw_st2110_20"] = raw_raster(executable)
        report["generic_synthesis"] = [synthesize(args, directory / f"{top}-{lanes}", top, lanes)
                                       for top in ("packet_arbiter", TOP) for lanes in (1, 2, 4)]
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{sum(case['exact_packets'] for case in report['simulation'])} exact packets in 12 cases")


if __name__ == "__main__":
    main()
