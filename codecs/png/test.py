"""Measure PNG RTL and verify lossless reconstruction with zlib and FFmpeg."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "streaming"))
from benchmark import frame_budget, model_version, netlist_cells
from test import build_model, verilator_command


TOP = "png_stream_encoder"
SOURCES = ("deflate_fixed_zlib.sv", f"{TOP}.sv")
PIXEL_FORMAT = {1: "gray", 3: "rgb24", 4: "rgba"}
COLOR_TYPE = {1: 0, 3: 2, 4: 6}
CLOCKS = (100, 200)
CHUNK_BYTES = 1024


def verify_chunks(encoded, source, case, channels):
    if encoded[:8] != bytes.fromhex("89504e470d0a1a0a"):
        raise ValueError("invalid PNG signature")
    chunks = []
    view = memoryview(encoded)
    offset = 8
    while offset < len(view):
        size, kind = struct.unpack_from(">I4s", view, offset)
        end = offset + 8 + size
        if end + 4 > len(view):
            raise ValueError("truncated PNG chunk")
        if zlib.crc32(view[offset + 4:end]) != struct.unpack_from(">I", view, end)[0]:
            raise ValueError(f"bad CRC for {kind!r}")
        chunks.append((kind, view[offset + 8:end]))
        offset = end + 4
    width, height = case["width"], case["height"]
    header = struct.pack(">IIBBBBB", width, height, 8, COLOR_TYPE[channels], 0, 0, 0)
    if (len(chunks) < 3 or chunks[0] != (b"IHDR", header) or chunks[-1] != (b"IEND", b"")
            or any(kind != b"IDAT" or not data or len(data) > CHUNK_BYTES for kind, data in chunks[1:-1])):
        raise ValueError("unexpected PNG profile or chunk sequence")
    extent = width * channels
    flate = zlib.decompressobj()
    filtered = flate.decompress(b"".join(data for _, data in chunks[1:-1]), height * (extent + 1) + 1)
    if len(filtered) != height * (extent + 1) or not flate.eof or flate.unused_data or flate.unconsumed_tail:
        raise ValueError("unexpected zlib stream boundary or sample count")
    sub = case["sub_filter"]
    for row in range(height):
        original = source[row * extent:(row + 1) * extent]
        start = row * (extent + 1)
        expected = original
        if sub:
            expected = original[:channels] + bytes((right - left) & 255 for right, left in
                                                   zip(original[channels:], original))
        if filtered[start] != sub or filtered[start + 1:start + 1 + extent] != expected:
            raise ValueError(f"filter predictor differs from source in row {row}")
    return len(chunks) - 2


def simulate(args, directory, channels, matches):
    directory.mkdir()
    model = build_model(args, TOP, [*(HERE / name for name in SOURCES), HERE / f"{TOP}_tb.cpp"],
                        directory, (f"-GCHANNELS={channels}", f"-GRUN_MATCH={matches}"))
    full = channels == 3 and not args.quick
    data = subprocess.check_output([str(model), str(directory), str(channels), "full" if full else "quick"],
                                   text=True)
    rows = []
    for raw in csv.DictReader(io.StringIO(data)):
        fixture = raw.pop("fixture")
        case = {key: int(value) for key, value in raw.items()}
        source = (directory / f"{fixture}.raw").read_bytes()
        path = directory / f"{fixture}.png"
        png = path.read_bytes()
        if len(source) != case["width"] * case["height"] * channels or len(png) != case["encoded_bytes"]:
            raise ValueError(f"{fixture}: fixture size mismatch")
        chunks = verify_chunks(png, source, case, channels)
        restored = subprocess.check_output([
            args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-frames:v", "1",
            "-threads:v", "1", "-c:v", "rawvideo", "-pix_fmt", PIXEL_FORMAT[channels], "-f", "rawvideo", "-"])
        if restored != source:
            raise ValueError(f"{fixture}: independent PNG decode changed the source")
        rows.append({"fixture": fixture, **case, "idat_chunks": chunks,
                     "source_sha256": hashlib.sha256(source).hexdigest(),
                     "decoded_sha256": hashlib.sha256(restored).hexdigest(),
                     "encoded_sha256": hashlib.sha256(png).hexdigest(), "sample_mismatches": 0,
                     "psnr_db": "+inf", "compressed_to_raw_ratio": round(len(png) / len(source), 6),
                     **frame_budget(1, case["cycles"], case["cycles"], CLOCKS)})
    if len(rows) != (9 if full else 6) or not any(row["idat_chunks"] > 1 for row in rows):
        raise ValueError("PNG regression requires every fixture and a multi-IDAT image")
    return rows


def synthesize(args, directory, channels, matches):
    directory.mkdir()
    for name in SOURCES:
        shutil.copyfile(HERE / name, directory / name)
    flow = ("read_verilog -sv " + " ".join(SOURCES) + "\n"
            f"hierarchy -check -top {TOP} -chparam CHANNELS {channels} -chparam RUN_MATCH {matches}\n"
            "proc\nflatten\nopt\nmemory -nomap\nopt\ncheck -assert\n"
            "techmap\nopt\nabc -lut 6\ncheck -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    cells = netlist_cells(directory / "lut6.json", TOP)
    mapped = Counter(cell["type"] for cell in cells)
    unexpected = {cell for cell in mapped if "DFF" not in cell and cell not in ("$lut", "$mem_v2", "$scopeinfo")}
    memories = [{"name": cell["parameters"]["MEMID"].lstrip("\\"),
                 "bits": int(cell["parameters"]["WIDTH"], 2) * int(cell["parameters"]["SIZE"], 2)}
                for cell in cells if cell["type"] == "$mem_v2"]
    if unexpected or {m["name"]: m["bits"] for m in memories}.get("bank") != 8 * CHUNK_BYTES:
        raise ValueError(f"unexpected memory or partial generic mapping: {unexpected}, {memories}")
    return {"logical_memories": memories, "logical_memory_bits": sum(m["bits"] for m in memories),
            "lut6_excluding_memories": mapped["$lut"],
            "ff_bits_excluding_memories": sum(count for cell, count in mapped.items() if "DFF" in cell)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys executable")
    parser.add_argument("--quick", action="store_true", help="omit full-HD fixtures")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    versions = {"verilator": model_version(verilator_command(args, "--version")),
                "ffmpeg": model_version([args.ffmpeg, "-version"]), "zlib": zlib.ZLIB_RUNTIME_VERSION}
    if args.yosys:
        versions["yosys"] = model_version([args.yosys, "-V"])
    configurations = []
    with tempfile.TemporaryDirectory(prefix="transcodium-png-") as temp:
        root = Path(temp)
        for channels, matches in ((3, 1), (3, 0), (1, 1), (4, 1)):
            config = {"channels": channels, "distance_one_matches": bool(matches)}
            name = f"{channels}-{matches}"
            config["simulation"] = simulate(args, root / name, channels, matches)
            if args.yosys:
                config["generic_synthesis"] = synthesize(args, root / f"{name}-synth", channels, matches)
            configurations.append(config)
    report = {"schema_version": 1, "profile": "8-bit PNG fixed Huffman, None or Sub filter",
              "clock_scenarios_mhz": CLOCKS, "tools": versions, "idat_max_bytes": CHUNK_BYTES,
              "configurations": configurations,
              "source_sha256": {name: hashlib.sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                                for name in (*SOURCES, f"{TOP}_tb.cpp", "test.py")}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{sum(len(config['simulation']) for config in configurations)} PNG fixtures reconstructed exactly")


if __name__ == "__main__":
    main()
