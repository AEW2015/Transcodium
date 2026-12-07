"""Verify lossless JPEG-LS RTL against FFmpeg and report generic area and cycles."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "streaming"), str(ROOT / "benchmarks" / "streaming")]
from benchmark import frame_budget, model_version, netlist_cells
from codec_controls import file_sha256
from test import build_model, verilator_command


TOP = "jpegls_gray_encoder"
SOURCES = ("jpegls_entropy_bytes.sv", f"{TOP}.sv")
CLOCKS = (100, 200)


def simulate(args, directory):
    directory.mkdir()
    model = build_model(args, TOP, [*(HERE / name for name in SOURCES), HERE / f"{TOP}_tb.cpp"],
                        directory)
    csv_text = subprocess.check_output([str(model), str(directory), "quick" if args.quick else "full"],
                                       text=True)
    rows = []
    for raw in csv.DictReader(io.StringIO(csv_text)):
        fixture = raw.pop("fixture")
        case = {key: int(value) for key, value in raw.items()}
        original = (directory / f"{fixture}.gray").read_bytes()
        compressed = directory / f"{fixture}.jls"
        try:
            restored = subprocess.check_output([
                args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-c:v", "jpegls",
                "-i", str(compressed), "-pix_fmt", "gray", "-threads:v", "1",
                "-f", "rawvideo", "-c:v", "rawvideo", "-"])
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f"{fixture}: JPEG-LS decode failed") from error
        if len(original) != case["pixels"] or len(restored) != len(original):
            raise ValueError(f"{fixture}: wrong decoded raster size")
        if restored != original:
            wrong = next(index for index, pair in enumerate(zip(original, restored)) if pair[0] != pair[1])
            raise ValueError(f"{fixture}: sample {wrong} was {restored[wrong]} instead of {original[wrong]}")
        if compressed.stat().st_size != case["encoded_bytes"]:
            raise ValueError(f"{fixture}: size does not match the reported bytes")
        rows.append({"fixture": fixture, **case,
                     "source_sha256": hashlib.sha256(original).hexdigest(),
                     "decoded_sha256": hashlib.sha256(restored).hexdigest(),
                     "encoded_sha256": file_sha256(compressed),
                     "sample_mismatches": 0, "psnr_db": "+inf",
                     "encoded_bits_per_pixel": round(8 * case["encoded_bytes"] / case["pixels"], 6),
                     **frame_budget(1, case["cycles"], case["cycles"], CLOCKS)})
    if len(rows) != (7 if args.quick else 9) or not sum(row["stuffed_bits"] for row in rows):
        raise ValueError("JPEG-LS regression requires every fixture and at least one stuffed bit")
    return rows


def synthesize(args, directory):
    directory.mkdir()
    for name in SOURCES:
        shutil.copyfile(HERE / name, directory / name)
    flow = ("read_verilog -sv " + " ".join(SOURCES) + "\n"
            f"hierarchy -check -top {TOP}\n"
            "proc\nflatten\nopt\nmemory -nomap\nopt\ncheck -assert\n"
            "write_json coarse.json\ntechmap\nopt\nabc -lut 6 -script \"+strash; if\"\n"
            "check -assert\nscc -expect 0\nwrite_json lut6.json\nwrite_verilog -noattr -simple-lhs generic.v\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    coarse = netlist_cells(directory / "coarse.json", TOP)
    memories = [{"name": cell["parameters"]["MEMID"].lstrip("\\"),
                 "width": int(cell["parameters"]["WIDTH"], 2),
                 "depth": int(cell["parameters"]["SIZE"], 2),
                 "read_ports": int(cell["parameters"]["RD_PORTS"], 2),
                 "write_ports": int(cell["parameters"]["WR_PORTS"], 2)}
                for cell in coarse if cell["type"] == "$mem_v2"]
    by_name = {block["name"]: (block["width"], block["depth"]) for block in memories}
    if by_name.get("contexts") != (39, 367) or by_name.get("line_pixels") != (8, 2048):
        raise ValueError(f"expected 367 adaptive contexts and a 2048-sample line buffer, got {by_name}")
    mapped = Counter(cell["type"] for cell in netlist_cells(directory / "lut6.json", TOP))
    unexpected = {cell for cell in mapped if "DFF" not in cell
                  and cell not in ("$lut", "$mem_v2", "$scopeinfo")}
    if unexpected or mapped["$mem_v2"] != len(memories):
        raise ValueError(f"unexpected partial mapping: {unexpected}, {mapped}")
    return {"abc_mapping_script": "strash; if", "logical_memories": memories,
            "logical_memory_bits": sum(block["width"] * block["depth"] for block in memories),
            "lut6_excluding_memories": mapped["$lut"],
            "ff_bits_excluding_memories": sum(count for cell, count in mapped.items() if "DFF" in cell)}


def verify_netlist(args, directory, synthesis, expected):
    directory.mkdir()
    model = build_model(args, TOP, [synthesis / "generic.v", HERE / f"{TOP}_tb.cpp"], directory,
                        ("-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-WIDTH",
                         "-Wno-UNDRIVEN", "-Wno-UNOPTFLAT"))
    scope = "full" if args.mapped_full_hd else "quick"
    replay = subprocess.run([str(model), str(directory), scope], capture_output=True, text=True)
    mapped_cycles = {row["fixture"]: int(row["cycles"]) for row in csv.DictReader(io.StringIO(replay.stdout))}
    count = 0
    for case in expected:
        if not args.mapped_full_hd and case["fixture"].startswith("hd_"):
            continue
        path = directory / f"{case['fixture']}.jls"
        if (not path.is_file() or file_sha256(path) != case["encoded_sha256"] or
                mapped_cycles.get(case["fixture"]) != case["cycles"]):
            return {"status": "failed", "exact_codestreams": count, "first_mismatch": case["fixture"],
                    "scope": scope, "replay_error": replay.stderr.strip() or None}
        count += 1
    return {"status": "verified" if not replay.returncode else "failed", "scope": scope,
            "exact_codestreams": count, "cycle_counts_matched": count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys executable")
    parser.add_argument("--quick", action="store_true", help="omit the full-HD fixtures")
    parser.add_argument("--mapped-full-hd", action="store_true", help="also run full-HD on the mapped netlist")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mapped_full_hd and (not args.yosys or args.quick):
        parser.error("--mapped-full-hd requires --yosys and the full RTL run")
    versions = {"verilator": model_version(verilator_command(args, "--version")),
                "ffmpeg": model_version([args.ffmpeg, "-version"])}
    with tempfile.TemporaryDirectory(prefix="transcodium-jpegls-") as temp:
        directory = Path(temp)
        simulation = simulate(args, directory / "simulation")
        report = {"schema_version": 1, "profile": "8-bit grayscale JPEG-LS lossless",
                  "tools": versions, "clock_scenarios_mhz": CLOCKS, "simulation": simulation,
                  "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                    for name in (*SOURCES, f"{TOP}_tb.cpp", "test.py")}}
        if args.yosys:
            versions["yosys"] = model_version([args.yosys, "-V"])
            report["generic_synthesis"] = synthesize(args, directory / "synthesis")
            report["generic_netlist_verification"] = verify_netlist(
                args, directory / "netlist", directory / "synthesis", simulation)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{len(simulation)} images decoded losslessly")
    gate = report.get("generic_netlist_verification")
    if gate:
        print(f"generic netlist replay: {gate}")
        return int(gate["status"] != "verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
