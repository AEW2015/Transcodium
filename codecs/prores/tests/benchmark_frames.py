"""Replay the Agilex 5 ProRes decoder through a generic bounded-memory model."""

import argparse
from array import array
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
ROOT = HERE.parents[2]
STREAMING = ROOT / "streaming"
BENCHMARKS = ROOT / "benchmarks" / "streaming"
sys.path[:0] = [str(STREAMING), str(BENCHMARKS)]
from benchmark import frame_budget, model_version, netlist_cells
from codec_controls import check, ffmpeg, file_sha256
from test import build_model, score, verilator_command


WIDTH, HEIGHT, FPS = 3840, 2160, 30
FRAME_BYTES = WIDTH * HEIGHT * 4
CLOCKS = (100, 200)
TOP = "prores_frame_decode"
BOARD = ROOT / "boards" / "agilex5" / "quartus" / "design" / "codec"
RTL = tuple(BOARD / f"{module}.sv" for module in ("prores_uhd_parser", "prores_coefficients",
            "prores_idct8_1d", "prores_idct8x8", "prores_plane_decode", TOP))
TB = HERE / "prores_frame_benchmark_tb.cpp"
TIME = STREAMING / "verilator_time.cpp"


def prepare(args, directory):
    source, encoded, stock = (directory / name for name in ("source.yuv", "software.mov", "stock.yuv"))
    with source.open("wb") as raw:
        for frame in range(args.frames):
            scene = directory / f"scene-{frame}.yuv"
            texture = f"hue=h={frame*41},noise=alls=3:allf=t+u:all_seed={4117+7*frame}" if frame % 2 else "null"
            check(ffmpeg(args.ffmpeg) + ["-f", "lavfi", "-i", f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}",
                  "-vf", texture, "-frames:v", "1", "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt",
                  "yuv422p10le", "-f", "rawvideo", str(scene)])
            samples = scene.read_bytes()
            if len(samples) != FRAME_BYTES:
                raise ValueError("ProRes source generator did not produce a complete UHD raster")
            raw.write(samples)
    check(ffmpeg(args.ffmpeg) + ["-f", "rawvideo", "-pixel_format", "yuv422p10le", "-video_size", "3840x2160",
          "-framerate", str(FPS), "-i", str(source), "-an",
          "-vf", "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
          "-threads:v", "2", "-c:v", "prores_ks",
          "-profile:v", "standard", "-mbs_per_slice", "8", "-pix_fmt", "yuv422p10le",
          "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
          str(encoded)])
    probe = json.loads(check([args.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_packets",
                              "-show_entries", "packet=pos,size", "-of", "json", str(encoded)]))
    packets = []
    with encoded.open("rb") as stream:
        for index, row in enumerate(probe["packets"]):
            stream.seek(int(row["pos"]))
            size = int(row["size"])
            data = stream.read(size)
            if len(data) != size or data[4:8] != b"icpf" or size > 0x800000:
                raise ValueError("unsupported ProRes packet extent or signature")
            path = directory / f"packet-{index}.icpf"
            path.write_bytes(data)
            packets.append(path)
    if len(packets) != args.frames:
        raise ValueError("wrong encoded picture count")
    check(ffmpeg(args.ffmpeg) + ["-threads:v", "1", "-c:v", "prores", "-i", str(encoded), "-an", "-threads:v", "1",
          "-c:v", "rawvideo", "-pix_fmt", "yuv422p10le", "-fps_mode", "passthrough", "-f", "rawvideo", str(stock)])
    if stock.stat().st_size != FRAME_BYTES * args.frames:
        raise ValueError("stock ProRes decoder did not produce every UHD raster")
    return source, stock, packets


def unpack(data):
    values = array("H")
    values.frombytes(data)
    if sys.byteorder == "big":
        values.byteswap()
    return values


def compare(reference, candidate):
    inputs = unpack(reference)
    outputs = unpack(candidate)
    metrics = {}
    start = 0
    for plane, size in (("y", WIDTH * HEIGHT), ("cb", WIDTH * HEIGHT // 2), ("cr", WIDTH * HEIGHT // 2)):
        left, right = inputs[start:start+size], outputs[start:start+size]
        if left == right:
            metrics[plane] = score(size, 0, 0, 0, 10)
        else:
            mismatches, squared_error, maximum = 0, 0, 0
            for original, actual in zip(left, right, strict=True):
                delta = abs(original - actual)
                if delta:
                    mismatches += 1
                    squared_error += delta * delta
                    maximum = max(maximum, delta)
            metrics[plane] = score(size, mismatches, squared_error, maximum, 10)
        start += size
    return metrics


def quality(args, raw, stock, output):
    rows = []
    with raw.open("rb") as source, stock.open("rb") as oracle, output.open("rb") as hardware:
        for picture in range(args.frames):
            original, expected, received = (stream.read(FRAME_BYTES) for stream in (source, oracle, hardware))
            implementation = compare(expected, received)
            if max(plane["max_absolute_error"] for plane in implementation.values()) > 2:
                raise ValueError(f"picture {picture}: RTL ProRes reconstruction differs from the independent decode "
                                 f"beyond two code values: {implementation}")
            rows.append({"picture": picture, "source_sha256": hashlib.sha256(original).hexdigest(),
                         "stock_decoded_sha256": hashlib.sha256(expected).hexdigest(),
                         "rtl_decoded_sha256": hashlib.sha256(received).hexdigest(),
                         "against_stock_10bit_reconstruction": implementation,
                         "against_original_10bit_source": compare(original, received)})
    return rows


def measure(args, directory, packets):
    runs = []
    raster_hash = None
    quality_file = directory / "canonical.yuv"
    for overlap in (False, True):
        work = directory / f"build-{int(overlap)}"
        work.mkdir()
        model = build_model(args, TOP, [*RTL, TB, TIME], work, ("-Wno-fatal", f"-GOVERLAP={int(overlap)}"))
        for latency, stalls in args.scenarios:
            output = directory / f"case-{int(overlap)}-{latency}-{int(stalls)}.yuv"
            text = check([str(model), str(latency), str(int(stalls)), str(output), *map(str, packets)])
            rows = [{key: int(value) for key, value in row.items()} for row in csv.DictReader(io.StringIO(text))]
            if len(rows) != len(packets) or output.stat().st_size != len(rows) * FRAME_BYTES:
                raise ValueError("ProRes replay produced an incomplete frame set")
            digest = file_sha256(output)
            if raster_hash is None:
                raster_hash = digest
                output.replace(quality_file)
            elif raster_hash != digest:
                raise ValueError("ProRes pixels changed with interface stalls or overlapped decode")
            else:
                output.unlink()
            cycles = sum(row["cycles"] for row in rows)
            runs.append({"overlap": overlap, "read_latency_cycles": latency, "seeded_stalls": stalls,
                         "cycles": cycles, "decoded_sha256": digest, "frames": rows,
                         **frame_budget(len(rows), cycles, max(row["cycles"] for row in rows), CLOCKS)})
            print(f"overlap={int(overlap)}, read latency={latency}, stalls={int(stalls)}: {cycles} cycles", flush=True)
    return runs, quality_file


def synthesize(args, directory, overlap):
    directory.mkdir()
    for unit in RTL:
        shutil.copyfile(unit, directory / unit.name)
    flow = (f"read_slang -j 1 --top {TOP} -G OVERLAP={overlap} " + " ".join(unit.name for unit in RTL) + "\n"
            f"hierarchy -check -top {TOP}\nproc\nflatten\nopt\nmemory -nomap\nopt\ncheck -assert\n"
            "write_json coarse.json\ntechmap\nopt\nabc -lut 6 -script \"+strash; if\"\n"
            "check -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    try:
        process = subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, text=True,
                                 capture_output=True, timeout=args.synthesis_seconds)
        mapping_status = {"status": "mapped"} if not process.returncode else {
            "status": "failed", "detail": " | ".join(process.stderr.strip().splitlines()[-6:])}
    except subprocess.TimeoutExpired:
        mapping_status = {"status": "timed_out", "timeout_seconds": args.synthesis_seconds}
    coarse_path = directory / "coarse.json"
    if coarse_path.is_file():
        coarse = list(netlist_cells(coarse_path, TOP))
        memories = [cell["parameters"] for cell in coarse if cell["type"] == "$mem_v2"]
        mapping_status.update(logical_memory_bits=sum(int(cell["WIDTH"], 2) * int(cell["SIZE"], 2)
                                                      for cell in memories),
                              coarse_cell_counts=dict(Counter(cell["type"] for cell in coarse)))
    if mapping_status["status"] == "mapped":
        mapped = Counter(cell["type"] for cell in netlist_cells(directory / "lut6.json", TOP))
        other = {kind for kind in mapped if "DFF" not in kind and kind not in ("$lut", "$mem_v2", "$scopeinfo")}
        if other:
            raise ValueError(f"partial ProRes LUT mapping: {sorted(other)}")
        mapping_status.update(lut6_excluding_memories=mapped["$lut"], flip_flop_bits_excluding_memories=sum(
            count for kind, count in mapped.items() if "DFF" in kind), abc_mapping_script="strash; if")
    return mapping_status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--yosys", help="Yosys with the Slang SystemVerilog frontend")
    parser.add_argument("--synthesis-seconds", type=int, default=300, help="timeout for one generic mapping run")
    parser.add_argument("--frames", type=int, default=2)
    parser.add_argument("--quick", action="store_true", help="run only the minimum-latency scenario")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.frames < 1 or args.synthesis_seconds < 1:
        parser.error("use at least one frame and a positive synthesis timeout")
    args.scenarios = ((1, False),) if args.quick else ((1, False), (8, False), (8, True), (32, True))
    with tempfile.TemporaryDirectory(prefix="transcodium-prores-frames-") as temp:
        directory = Path(temp)
        source, stock, packets = prepare(args, directory)
        runs, canonical = measure(args, directory, packets)
        report = {"schema_version": 1, "profile": "progressive 3840×2160 ProRes 422 Standard, 10-bit",
                  "frames_per_run": args.frames, "memory_boundary": "one outstanding byte-addressed read",
                  "clock_scenarios_mhz": CLOCKS,
                  "tools": {"verilator": model_version(verilator_command(args, "--version")),
                            "ffmpeg": check([args.ffmpeg, "-version"]).splitlines()[0],
                            "ffprobe": check([args.ffprobe, "-version"]).splitlines()[0]},
                  "input_packets": [{"bytes": packet.stat().st_size, "sha256": file_sha256(packet)} for packet in packets],
                  "simulations": runs, "quality": quality(args, source, stock, canonical),
                  "source_sha256": {path.relative_to(ROOT).as_posix(): hashlib.sha256(
                      path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for path in
                      (*RTL, TB, TIME, Path(__file__))}}
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if args.yosys:
            report["tools"]["yosys"] = model_version([args.yosys, "-V"])
            report["generic_synthesis"] = {str(overlap): synthesize(args, directory / f"synth-{overlap}", overlap)
                                           for overlap in (0, 1)}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
