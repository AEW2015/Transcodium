"""Measure Ut Video slice RTL and independently decode complete ULY2 AVI pictures."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "streaming"), str(ROOT / "benchmarks" / "streaming")]
from avi_fixture import avi
from benchmark import frame_budget, mapped_area, model_version
from test import build_model, verilator_command


TOP = "utvideo_slice_encoder"
RTL = [ROOT / "codecs" / "primitives" / name for name in ("delta_huffman4.sv", "msb_word_packer.sv")]
RTL.append(HERE / f"{TOP}.sv")
TB = HERE / f"{TOP}_tb.cpp"
CLOCKS = (100, 200)


def huffman_lengths(short):
    if not short:
        return bytes([8] * 256)
    return bytes([1, 3, 9, 9] + [10] * 250 + [9, 3])


def make_plane(width, height, plane, frame, pattern):
    if pattern == "flat":
        return bytes([73 + 29 * plane + frame]) * (width * height)
    if pattern == "noise":
        return random.Random(1100 + 23 * plane + frame).randbytes(width * height)
    if pattern == "all_deltas":
        result = bytearray()
        for row in range(height):
            previous = 128
            for x in range(width):
                previous = (previous + x + row + plane + frame) & 255
                result.append(previous)
        return bytes(result)
    return bytes((x + 3 * y + (x // 41) * 12 + 23 * plane + frame * 7) & 255
                 for y in range(height) for x in range(width))


def fixtures(directory, quick):
    # The same slice count applies to all planes of each AVI stream.
    cases = [("small_one", 2, 1, 1, 1, "noise", True), ("small_tails", 6, 1, 1, 1, "noise", False),
             ("all_deltas", 520, 3, 3, 1, "all_deltas", True),
             ("sequence", 318, 171, 4, 3, "chart", True)]
    if not quick:
        cases.extend([("hd_flat", 1920, 1080, 1, 1, "flat", False),
                      ("hd_chart", 1920, 1080, 4, 1, "chart", False),
                      ("hd_noise", 1920, 1080, 4, 1, "noise", True)])
    expected = {}
    with (directory / "manifest.txt").open("w", encoding="ascii") as manifest:
        for name, width, height, slices, frames, pattern, stalls in cases:
            assembled = []
            for frame in range(frames):
                plane_data = [make_plane(width >> bool(plane), height, plane, frame, pattern) for plane in range(3)]
                reference = b"".join(plane_data)
                (directory / f"{name}-{frame}.yuv").write_bytes(reference)
                pending = []
                for plane, source in enumerate(plane_data):
                    plane_width = width >> bool(plane)
                    names = []
                    for index in range(slices):
                        start = (height * index // slices) * plane_width
                        end = (height * (index + 1) // slices) * plane_width
                        tag = f"{name}-{frame}-{plane}-{index}"
                        manifest.write(f"{tag} {int(stalls)}\n")
                        (directory / f"{tag}.raw").write_bytes(source[start:end])
                        names.append(tag)
                    pending.append(names)
                assembled.append(pending)
            expected[name] = {"width": width, "height": height, "slices_per_plane": slices,
                              "stalls": stalls, "assemblies": assembled}
    return expected


def verify(args, directory, prepared, results, apply_short):
    reports = []
    for name, case in prepared.items():
        assemblies = case.pop("assemblies")
        width, height, slices = case["width"], case["height"], case["slices_per_plane"]
        packets, reference, frame_results = [], [], []
        for index, slot in enumerate(assemblies):
            coded = bytearray()
            rows = []
            for plane in slot:
                coded.extend(huffman_lengths(apply_short))
                end_offset = 0
                for tag in plane:
                    measurement = results.pop(tag)
                    if measurement["samples"] != (directory / f"{tag}.raw").stat().st_size:
                        raise ValueError(f"{tag}: wrong sample count")
                    if measurement["encoded_bytes"] != (directory / f"{tag}.payload").stat().st_size:
                        raise ValueError(f"{tag}: wrong byte count")
                    end_offset += measurement["encoded_bytes"]
                    coded.extend(struct.pack("<I", end_offset))
                    rows.append(measurement)
                for tag in plane:
                    coded.extend((directory / f"{tag}.payload").read_bytes())
            coded.extend(struct.pack("<I", 1 << 8))  # left predictor
            packets.append(bytes(coded))
            reference.append((directory / f"{name}-{index}.yuv").read_bytes())
            cycles = sum(row["cycles"] for row in rows)
            frame_results.append({"frame": index, "cycles": cycles,
                                  "coded_picture_bytes": len(coded), "slice_payload_bytes": sum(
                                      row["encoded_bytes"] for row in rows), "per_slice": rows,
                                  "coded_picture_sha256": hashlib.sha256(coded).hexdigest(),
                                  **frame_budget(1, cycles, cycles, CLOCKS)})
        path = directory / f"{name}.avi"
        # Version, source format, frame-info size, progressive slice count minus one.
        extra = b"\0\0\0\x01YUY2" + struct.pack("<II", 4, (slices - 1) << 24)
        avi(path, packets, width, height, b"ULY2", extra)
        output = subprocess.check_output([args.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(path),
                                          "-an", "-threads:v", "1", "-c:v", "rawvideo", "-pix_fmt", "yuv422p",
                                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
        if output != b"".join(reference):
            raise ValueError(f"{name}: independently decoded Ut Video samples differ from the source")
        extent = width * height * 2
        for index, row in enumerate(frame_results):
            row.update(sample_mismatches=0, psnr_db="+inf",
                       source_sha256=hashlib.sha256(reference[index]).hexdigest(),
                       decoded_sha256=hashlib.sha256(output[index*extent:(index+1)*extent]).hexdigest())
        reports.append({"fixture": name, **case, "frames": frame_results})
    if results:
        raise ValueError("unmatched simulation output")
    return reports


def synthesize(args, directory, short):
    directory.mkdir()
    for path in RTL:
        shutil.copyfile(path, directory / path.name)
    flow = ("read_verilog -sv " + " ".join(path.name for path in RTL) + "\n"
            f"hierarchy -check -top {TOP} -chparam SHORT_DELTAS {int(short)}\n"
            f"synth -flatten -top {TOP} -noabc\ncheck -assert\ndesign -save gates\n"
            "abc -lut 4\ncheck -assert\nwrite_json lut4.json\n"
            "design -load gates\nabc -lut 6\ncheck -assert\nscc -expect 0\nwrite_json lut6.json\n")
    (directory / "flow.ys").write_text(flow, encoding="ascii")
    subprocess.run([args.yosys, "-Q", "-q", "-s", "flow.ys"], cwd=directory, check=True)
    return {"lut4": mapped_area(directory / "lut4.json", TOP), "lut6": mapped_area(directory / "lut6.json", TOP)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--bash", default="bash", help="MSYS2 Bash on Windows")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--yosys", help="optional Yosys or yowasp-yosys executable")
    parser.add_argument("--quick", action="store_true", help="omit full-HD fixtures")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tools = {"verilator": model_version(verilator_command(args, "--version")),
             "ffmpeg": model_version([args.ffmpeg, "-version"])}
    if args.yosys:
        tools["yosys"] = model_version([args.yosys, "-V"])
    results = []
    with tempfile.TemporaryDirectory(prefix="transcodium-ut-video-") as temp:
        root = Path(temp)
        for short in (False, True):
            work = root / f"sim-{int(short)}"
            work.mkdir()
            prepared = fixtures(work, args.quick)
            model = build_model(args, TOP, [*RTL, TB], work, (f"-GSHORT_DELTAS={int(short)}",))
            text = subprocess.check_output([str(model), str(work)], text=True)
            rows = {}
            for raw in csv.DictReader(io.StringIO(text)):
                name = raw.pop("slice")
                if name in rows:
                    raise ValueError(f"duplicate slice {name}")
                rows[name] = {key: int(value) for key, value in raw.items()}
            row = {"short_delta_table": short, "simulation": verify(args, work, prepared, rows, short)}
            if args.yosys:
                row["generic_synthesis"] = synthesize(args, root / f"synth-{int(short)}", short)
            results.append(row)
    report = {"schema_version": 1, "profile": "Ut Video ULY2 progressive, left predictor, 8-bit 4:2:2",
              "cycle_boundary": "serial RTL slice payloads with host plane headers and AVI packaging",
              "clock_scenarios_mhz": CLOCKS, "tools": tools, "configurations": results,
              "source_sha256": {path.relative_to(ROOT).as_posix(): hashlib.sha256(
                  path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for path in
                  (*RTL, TB, Path(__file__), ROOT / "benchmarks" / "streaming" / "avi_fixture.py")}}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{sum(len(item['frames']) for result in results for item in result['simulation'])} exact Ut Video frames")


if __name__ == "__main__":
    main()
