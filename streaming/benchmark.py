"""Collect generic synthesis estimates and cycle-accurate streaming benchmarks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from test import HERE, build_model, raw_quality, verilator_command, verify_qoi


MODES = ("RTP/UDP", "RTSP", "GigE Vision", "USB UVC", "ST 2110-20", "ST 2110-22",
         "NDI", "SRT", "RTMP", "MPEG-TS", "WebRTC", "HLS", "MPEG-DASH")


def model_version(command):
    return subprocess.check_output(command, text=True).splitlines()[0].strip()


def netlist_cells(path, top):
    return json.loads(path.read_text(encoding="utf-8"))["modules"][top]["cells"].values()


def mapped_area(path, top):
    cells = list(netlist_cells(path, top))
    luts = [cell for cell in cells if cell["type"] == "$lut"]
    registers = [cell for cell in cells if "DFF" in cell["type"]]
    other = sorted({cell["type"] for cell in cells
                    if cell["type"] not in ("$lut", "$scopeinfo") and "DFF" not in cell["type"]})
    if other:
        raise ValueError(f"{top}: unexpected unmapped cells {other}")
    drivers = {cell["connections"]["Y"][0]: cell["connections"]["A"] for cell in luts}
    depths = {}

    def depth(bit):
        if bit in drivers and bit not in depths:
            depths[bit] = 1 + max((depth(source) for source in drivers[bit]), default=0)
        return depths.get(bit, 0)

    return {"luts": len(luts), "ff_bits": len(registers),
            "longest_lut_path_levels": max((depth(bit) for bit in drivers), default=0)}


def synthesize(args, directory, top, mode=None):
    directory.mkdir()
    shutil.copyfile(HERE / f"{top}.sv", directory / f"{top}.sv")
    parameter = "OVERLAP_DRAIN" if top == "qoi_encoder" else "FIXED_MODE"
    override = f"chparam -set {parameter} {mode} {top}\n" if mode is not None else ""
    flow = (f"read_verilog -sv {top}.sv\n{override}"
            f"hierarchy -check -top {top}\nproc\nopt\nmemory_collect\n"
            "write_json logical.json\n"
            f"synth -top {top} -flatten -noabc\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    memories = [cell for cell in netlist_cells(directory / "logical.json", top)
                if cell["type"] == "$mem_v2"]
    memory_bits = sum(int(cell["parameters"]["WIDTH"], 2) * int(cell["parameters"]["SIZE"], 2)
                      for cell in memories)
    variant = ("overlap-drain" if mode else "baseline") if top == "qoi_encoder" else (
        "runtime-selectable" if mode is None else MODES[mode])
    return {"module": top, "mode": variant,
            "logical_memory_bits_before_mapping": memory_bits,
            "lut4": mapped_area(directory / "lut4.json", top),
            "lut6": mapped_area(directory / "lut6.json", top)}


def utilization(args, directory):
    directory.mkdir()
    variants = [("qoi_encoder", None), ("qoi_encoder", 1), ("stream_framer", None)]
    variants.extend(("stream_framer", mode) for mode in range(len(MODES)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        work = [pool.submit(synthesize, args, directory / str(index), top, mode)
                for index, (top, mode) in enumerate(variants)]
        return [item.result() for item in work]


def frame_budget(frame_count, cycles, worst_frame, clocks):
    return {
        "fps_at_assumed_clock": {str(clock): round(clock * 1e6 * frame_count / cycles, 4)
                                 for clock in clocks},
        "required_mhz_from_worst_frame": {str(fps): round(worst_frame * fps / 1e6, 4)
                                          for fps in (30, 60, 120)},
    }


def simulate(args, directory):
    directory.mkdir()
    top = "stream_bank"
    bank = build_model(args, top, [HERE / "stream_framer.sv", HERE / f"{top}.sv",
                                  HERE / f"{top}_tb.cpp"], directory)
    packets = list(csv.DictReader(io.StringIO(subprocess.check_output([str(bank)], text=True))))
    if len(packets) != 84:
        raise ValueError("expected 84 transport regression scenarios")
    paced = raw_quality(subprocess.check_output([str(bank), "cadence"], text=True))
    raster = subprocess.check_output([str(bank), "raster"], text=True)
    lanes = []
    for fields in csv.DictReader(io.StringIO(raster)):
        row = {key: int(value) for key, value in fields.items()}
        row["shared_sink"] = bool(row["shared_sink"])
        if (row["frames"] != 2 or row["sample_errors"] or
                row["samples"] != row["width"] * row["height"] * 2 * row["frames"] or
                row["rtp_bytes"] != (row["samples"] * 5 // 4) + row["packets"] * 20):
            raise ValueError(f"Unexpected raw video evidence: {row}")
        row["rtp_bytes_per_cycle"] = round(row["rtp_bytes"] / row["lane_cycles"], 6)
        row.update(frame_budget(row["frames"], row["lane_cycles"], row["max_frame_cycles"],
                                args.clock_mhz))
        lanes.append(row)
    if len(lanes) != 11:
        raise ValueError("expected 11 unpaced raw-video lane measurements")
    _, baseline_qoi = verify_qoi(args, directory, raster=True)
    overlap_dir = directory / "overlap"
    overlap_dir.mkdir()
    _, overlap_qoi = verify_qoi(args, overlap_dir, raster=True, overlap=True)
    for baseline, overlap in zip(baseline_qoi, overlap_qoi, strict=True):
        if (baseline["fixture"] != overlap["fixture"] or
                baseline["encoded_sha256"] != overlap["encoded_sha256"]):
            raise ValueError("Overlapping QOI drain changed the bitstream")
    for fixture in baseline_qoi + overlap_qoi:
        if not fixture["exact"]:
            raise ValueError(f"QOI quality failed for {fixture['fixture']}")
        pixels = fixture["width"] * fixture["height"]
        fixture["pixels_per_cycle"] = round(pixels / fixture["cycles"], 6)
        fixture["encoded_bytes_per_pixel"] = round(fixture["encoded_bytes"] / pixels, 6)
        fixture.update(frame_budget(1, fixture["cycles"], fixture["cycles"], args.clock_mhz))
    transport = [{
        "method": row["method"], "lanes": int(row["lanes"]), "stalls": bool(int(row["stalls"])),
        "packets": int(row["packets"]), "cycles": int(row["cycles"]),
        "output_bytes": int(row["output_bytes"]),
        "aggregate_bytes_per_cycle": float(row["aggregate_bytes_per_cycle"]),
        "lane_max_packet_cycles": [int(value) for value in row["lane_max_packet_cycles"].split("|")],
    } for row in packets]
    return {"transport_packet_scenarios": transport,
            "paced_raw_reference": {"width": 32, "height": 12, "clock_hz": 180000,
                                    "cases": len(paced),
                                    "frame_deadline_misses": sum(row["deadline_misses"] for row in paced),
                                    "quality_report": "quality.json"},
            "hd_st2110_20": lanes, "hd_qoi": {"baseline": baseline_qoi, "overlap_drain": overlap_qoi}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", default="yosys", help="native Yosys or yowasp-yosys")
    parser.add_argument("--clock-mhz", type=int, nargs="+", default=[100, 200])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if any(clock <= 0 for clock in args.clock_mhz):
        parser.error("clocks must be positive")
    versions = {"verilator": model_version(verilator_command(args, "--version")),
                "ffmpeg": model_version([args.ffmpeg, "-version"]),
                "yosys": model_version([args.yosys, "-V"])}
    with tempfile.TemporaryDirectory(prefix="transcodium-benchmark-") as temp:
        directory = Path(temp)
        with ThreadPoolExecutor(max_workers=2) as pool:
            area = pool.submit(utilization, args, directory / "synthesis")
            simulation = pool.submit(simulate, args, directory / "simulation")
            report = {"schema_version": 1, "tools": versions, "clock_scenarios_mhz": args.clock_mhz,
                      "source_sha256": {
                          name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                          for name in ("stream_framer.sv", "stream_bank.sv", "qoi_encoder.sv",
                                       "stream_bank_tb.cpp", "packet_vectors.hpp", "qoi_encoder_tb.cpp", "test.py",
                                       "benchmark.py")},
                      "generic_synthesis": area.result(), "simulation": simulation.result()}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
