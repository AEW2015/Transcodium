#!/usr/bin/env python3
"""Check the fixed AV1 camera syntax and decode tiles made from the private q120 trace."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
from struct import pack
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AV1 = HERE.parent
ENTROPY = AV1 / "entropy"
PREFIX = AV1 / "prefix"
RATE = ENTROPY / "rate"
RANGE_WRITER = AV1.parents[1] / "quartus/prores-hevc-1080p/pcm-rtl/av1_tile_range_writer.sv"
MODE = "av1_dc_mode_intervals"
TILE = "av1_dc_camera_tile_writer"
JOIN = "av1_camera_prefix_obu_tb"
MODE_SOURCES = (HERE / f"{MODE}.sv",)
TILE_SOURCES = (*MODE_SOURCES, HERE / f"{TILE}.sv", ENTROPY / "av1_coeff_cdf.sv", RANGE_WRITER)
JOIN_SOURCES = (PREFIX / f"{JOIN}.sv", PREFIX / "av1_camera_frame_prefix.sv", ENTROPY / "av1_two_tile_obu.sv")


def build(args, work, top, sources, harness):
    mdir = work / f"obj-{top}"
    lint = work / "lint.vlt"
    lint.write_text('`verilator_config\nlint_off -rule UNUSEDSIGNAL -file "*/av1_tile_range_writer.sv"\n')
    cmd = [args.verilator, "--cc", "--exe", "--build", "-j", "2", "-Wall", "-Wno-PINCONNECTEMPTY",
           f"-I{ENTROPY}", "--top-module", top, "--Mdir", mdir, lint, *sources, harness]
    log = work / f"build-{top}.log"
    with log.open("w") as logfile:
        build_result = subprocess.run(cmd, stdout=logfile, stderr=subprocess.STDOUT)
    if build_result.returncode:
        raise SystemExit(log.read_text())
    return mdir / f"V{top}"


def interval_test(args, work):
    oracle = work / "av1_dc_mode_ref"
    subprocess.run([args.cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", args.libaom_source,
                    "-I", args.libaom_build, HERE / "av1_dc_mode_ref.c",
                    args.libaom_build / "libaom.a", "-lm", "-pthread", "-o", oracle], check=True)
    adaptive, frozen = work / "adaptive.txt", work / "frozen.txt"
    for name, options in ((adaptive, ()), (frozen, ("--frozen",))):
        with name.open("w") as stream:
            subprocess.run([oracle, *options], stdout=stream, check=True)
    model = build(args, work, MODE, MODE_SOURCES, HERE / f"{MODE}_tb.cpp")
    intervals, stalls, cycles = map(int, subprocess.check_output([model, adaptive, frozen], text=True).split())
    return {"tiles": 3, "matched_intervals": intervals, "interval_stalls": stalls, "cycles": cycles}


def camera_test(args, work):
    sys.path.insert(0, str(RATE))
    from run_closed_loop_rate import join_reconstruction
    from trace_payload import digest, read_blocks, write_tile_events
    prefix = run_path(str(PREFIX / "test_av1_camera_frame_prefix.py"))
    obus = run_path(str(AV1 / "scan/replay_lossy_range.py"))["obus"]
    fields = [fields for fields, _ in prefix["camera_frames"](args.ffmpeg, args.camera_obu, obus)]
    for section, header in prefix["trace_sections"](args.ffmpeg, args.camera_obu):
        if section == "Sequence Header":
            prefix["require_profile"](header, {"enable_filter_intra": 1}, "q120 sequence")
    if any(config[0] != 120 or config[2] or any(config[5:9]) or not config[11] for config in fields):
        raise ValueError("q120 replay requires CDF updates, zero loop filtering and the reduced transform set")

    captures = [args.capture_directory / f"q120-{size}.yuv" for size in (32, 16)]
    traces = [path.with_suffix(".yuv.events") for path in captures]
    blocks = {}
    for path, planes in zip(traces, ({0}, {1, 2}), strict=True):
        for key, events in read_blocks(path, planes):
            if key in blocks:
                raise ValueError("duplicate transform trace block")
            blocks[key] = events
    if len(blocks) != len(fields) * 6120:
        raise ValueError("reference picture count differs from camera trace")

    model = build(args, work, TILE, TILE_SOURCES, HERE / f"{TILE}_tb.cpp")
    invocations = []
    event_counts = []
    tiles = []
    for frame in range(len(fields)):
        for tile in range(2):
            data, coded = (work / f"frame-{frame}-tile-{tile}.{ext}" for ext in ("events", "bin"))
            with data.open("w") as output:
                event_counts.append(write_tile_events(output, blocks, frame, tile))
            invocations.extend((data, coded))
            tiles.append(coded)
    summary = subprocess.check_output([model, *invocations], text=True).splitlines()
    frames = []
    fixture, joined = work / "frame-join-input.bin", work / "frame-obus.bin"
    with fixture.open("wb") as output:
        for i, config in enumerate(fields):
            paths = tiles[2 * i:2 * i + 2]
            lengths = tuple(path.stat().st_size for path in paths)
            output.write(pack("<12B2H", *config, *lengths))
            current_tiles = []
            for path, line, expected_events in zip(paths, summary[2 * i:2 * i + 2],
                                                   event_counts[2 * i:2 * i + 2], strict=True):
                leaves, events, size, encode, drain = map(int, line.split())
                if events != expected_events or leaves != 1020 or size != path.stat().st_size:
                    raise ValueError("tile RTL receipt differs from trace")
                output.write(path.read_bytes())
                current_tiles.append({"coefficient_events": events, "bytes": size, "encode_cycles": encode,
                                      "stalled_drain_cycles": drain, "tile_sha256": digest(path)})
            frames.append({"tiles": current_tiles})

    join_model = build(args, work, JOIN, JOIN_SOURCES, PREFIX / f"{JOIN}.cpp")
    count, stalls = map(int, subprocess.check_output([join_model, fixture, joined], text=True).split())
    if count != len(frames):
        raise ValueError("joined frame count differs from trace")
    output = work / "camera-rtl.obu"
    frame_sizes, packet_sizes = [], []
    packet_size = 0
    with output.open("wb") as stream:
        encoded = iter(obus(joined.read_bytes()))
        for kind, header, payload in obus(args.camera_obu.read_bytes()):
            if kind == 2 and packet_size:
                raise ValueError("temporal delimiter before the previous frame")
            if kind == 6:
                encoded_kind, header, payload = next(encoded)
                if encoded_kind != 6:
                    raise ValueError("expected a generated frame OBU")
                frame_sizes.append(len(header) + len(payload))
            elif kind not in (1, 2):
                raise ValueError("unexpected reference OBU type")
            packet_size += len(header) + len(payload)
            if kind == 6:
                packet_sizes.append(packet_size)
                packet_size = 0
            stream.write(header + payload)
        if next(encoded, None) is not None or packet_size:
            raise ValueError("unmatched generated frame or trailing reference data")
    expected = work / "expected.i420"
    join_reconstruction(captures, expected, count)
    expected_digest = digest(expected)
    decoders = {}
    for decoder in ("libdav1d", "libaom-av1"):
        decoded = work / f"{decoder}.i420"
        subprocess.run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "2",
                        "-f", "obu", "-c:v", decoder, "-i", output, "-f", "rawvideo",
                        "-pix_fmt", "yuv420p", "-threads", "2", decoded], check=True)
        decoders[decoder] = {"bytes": decoded.stat().st_size, "i420_sha256": digest(decoded)}
        if decoders[decoder]["i420_sha256"] != expected_digest:
            raise ValueError(f"{decoder} output differs from the closed-loop RTL reconstruction. See {decoded}")

    tile_reports = [tile for frame in frames for tile in frame["tiles"]]
    fps = Fraction(30000, 1001)
    duration = count / fps
    report = {"scope": "Private RTL coefficient trace, adaptive RTL mode and coefficient range coding, RTL frame OBU",
            "playback_fps": str(fps), "duration_seconds": float(duration),
            "elementary_bits_per_second": float(output.stat().st_size * 8 / duration),
            "frames": frames, "join_output_stalls": stalls, "bytes": output.stat().st_size,
            "maximum_tile_bytes": max(tile["bytes"] for tile in tile_reports),
            "maximum_frame_obu_bytes": max(frame_sizes),
            "maximum_complete_packet_bytes": max(packet_sizes),
            "maximum_serial_two_tile_encode_cycles": max(sum(tile["encode_cycles"] for tile in frame["tiles"])
                                                         for frame in frames),
            "maximum_serial_two_tile_encode_and_stalled_drain_cycles": max(
                sum(tile["encode_cycles"] + tile["stalled_drain_cycles"] for tile in frame["tiles"])
                for frame in frames),
            "camera_rtl_obu_sha256": digest(output), "decoders": decoders,
            "expected_i420_sha256": expected_digest, "header_reference_sha256": digest(args.camera_obu),
            "trace_sha256": [digest(path) for path in traces]}
    if args.scaler_i420:
        score = run_path(str(AV1.parents[1] / "tests/score_output_quality.py"))["measure"]
        metrics = score(args.ffmpeg, "1080p", fps, decoded, args.scaler_i420, output.stat().st_size)
        if metrics["frames"] != count or metrics["decoded_sha256"] != expected_digest:
            raise ValueError("quality input differs from the decoded RTL frames")
        report["quality"] = metrics
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new private scratch directory")
    parser.add_argument("--libaom-source", type=Path, required=True)
    parser.add_argument("--libaom-build", type=Path, required=True)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--camera-obu", type=Path)
    parser.add_argument("--capture-directory", type=Path)
    parser.add_argument("--scaler-i420", type=Path, help="matching P1 scaler frames in I420 for decoded video quality")
    args = parser.parse_args()
    if bool(args.camera_obu) != bool(args.capture_directory):
        parser.error("supply both the q120 camera header reference and the closed-loop trace directory")
    if args.scaler_i420 and not args.camera_obu:
        parser.error("camera replay is required for quality scoring")
    work = args.output.resolve()
    work.mkdir(mode=0o700)
    sources = (*MODE_SOURCES, Path(__file__), HERE / f"{MODE}_tb.cpp", HERE / "av1_dc_mode_ref.c")
    report = {"physical_hardware": False, "interval_comparison": interval_test(args, work)}
    if args.camera_obu:
        sources += (*TILE_SOURCES, *JOIN_SOURCES, ENTROPY / "av1_coeff_cdf_defaults.svh",
                    HERE / f"{TILE}_tb.cpp", PREFIX / f"{JOIN}.cpp", RATE / "trace_payload.py")
        report["closed_loop_camera"] = camera_test(args, work)
    report["source_sha256"] = {path.name: sha256(path.read_bytes()).hexdigest() for path in sources}
    text = json.dumps(report, indent=2) + "\n"
    (work / "result.json").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
