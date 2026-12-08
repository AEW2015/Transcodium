#!/usr/bin/env python3
"""Prepare an offline oracle for the timing-qualified restricted AV1 image."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

from board_top import HELPER, HERE, checked, require
from oracles import checked_planar_frames, full_camera_scaler, source_resolver, write_packet


BASE = "b665d2247c546cd326ca5896abb8e6f8b5d22c6f84eedae39fbcf4430a4a4832"
FRAME_BYTES = 1920 * 1080 * 3 // 2
digest = HELPER["digest"]


def capture(work, output, verilator, ffmpeg):
    report = full_camera_scaler()
    board = json.loads((HERE / "board.json").read_text())
    driver = checked(HERE / "av1_dc_gop1080_tb.cpp", board["oracle_generation"]["av1_reference_testbench_sha256"])
    fixture_path = checked(work / "fixture.json", report["original_fixture_sha256"])
    fixture = json.loads(fixture_path.read_text())
    scaler = checked(work / "p4-hd/rtl-1080p.nv12", report["rtl_1080p_nv12_sha256"])
    count = report["frames"]
    timestamps = report["source_timestamps"]
    require(count == len(fixture["frames"]) == len(timestamps) == 135, "expected the complete 135-picture camera clip")
    require(fixture["clip_sha256"] == report["source_clip_sha256"], "wrong camera clip")
    original_six = board["routes"]["p1"]["encoded_oracles"]
    output.mkdir(mode=0o700)
    fixture_output = output / "fixture"
    fixture_output.mkdir(mode=0o700)
    planar = output / "scaler.i420"
    with planar.open("xb") as stream:
        for frame in checked_planar_frames(scaler, count, fixture["frames"]):
            stream.write(frame)

    source = source_resolver(board)
    tool = HELPER["resolve_tool"](verilator)
    environment = HELPER["verilator_environment"](tool)
    obj = output / "obj"
    HELPER["run_logged"]([tool, "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj,
                         "--top-module", "av1_dc_gop1080", source("av1_tile_range_writer.sv"),
                         source("av1_dc_gop1080.sv"), driver], output, output / "build.log", environment)
    encoded = output / "oracle.obu"
    trace = output / "encode.log"
    HELPER["run_logged"]([obj / "Vav1_dc_gop1080", planar, encoded, Path("/dev/null")], output, trace)
    retired = re.findall(r"^(\d+) (\d+) \d+ \d+$", trace.read_text(), re.M)
    lengths = [int(size) for _, size in retired]
    require([int(index) for index, _ in retired] == list(range(count))
            and sum(lengths) == encoded.stat().st_size, "incomplete AV1 oracle")

    frames = []
    with (work / "input.prores").open("rb") as packets, encoded.open("rb") as av1:
        for index, (row, length, timestamp) in enumerate(zip(fixture["frames"], lengths, timestamps, strict=True)):
            require(packets.tell() == row["offset"], f"camera packet offset differs at {index}")
            packet = packets.read(row["bytes"])
            write_packet(fixture_output / f"frame-{index}.prores", packet,
                         {"bytes": row["bytes"], "sha256": row["packet_sha256"]})
            obu = av1.read(length)
            checksum = sha256(obu).hexdigest()
            if index < len(original_six["frames"]):
                expected = original_six["frames"][index]
                require(length == expected["bytes"] and checksum == expected["sha256"],
                        f"known physical baseline oracle differs at picture {index}")
            (fixture_output / f"frame-{index}.obu").write_bytes(obu)
            pts, dts, duration = timestamp
            frames.append({"pts": pts, "dts": dts, "duration": duration, "random_access": 1,
                           "keyframe": int(index % 3 == 0), "input_bytes": len(packet),
                           "input_sha256": row["packet_sha256"], "output_bytes": len(obu), "output_sha256": checksum})
        require(not packets.read(1) and not av1.read(1), "unexpected bytes after the full camera clip")
    require(len({row["input_sha256"] for row in frames}) == count, "camera fixture repeats pictures")
    decoders = {}
    for codec in ("libdav1d", "libaom-av1"):
        command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-f", "obu",
                   "-c:v", codec, "-i", encoded, "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"]
        with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
            checksum = sha256()
            total = 0
            while data := process.stdout.read(1024 * 1024):
                checksum.update(data)
                total += len(data)
            require(process.wait() == 0 and total == FRAME_BYTES * count, f"incomplete {codec} decode")
        decoders[codec] = checksum.hexdigest()
    require(len(set(decoders.values())) == 1, "the independent AV1 decoders disagreed")

    manifest = {"scope": "original ProRes packets and offline restricted AV1 comparison", "persona_id": 1,
                "source_sha256": fixture["clip_sha256"], "time_base": report["source_time_base"],
                "input_size": [3840, 2160], "output_size": [1920, 1080],
                "scaled_surface_sha256": report["rtl_1080p_nv12_sha256"], "i420_sha256": decoders, "frames": frames}
    manifest_path = fixture_output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    model = {"scope": "verified FPGA scaler simulation followed by a separate restricted AV1 encoder RTL oracle",
             "base_id": BASE, "route": "p1", "physical_hardware": False, "frames": count,
             "distinct_source_pictures": count, "capture_sha256": digest(encoded),
             "source_clip_sha256": fixture["clip_sha256"], "expected_hd_nv12_sha256": digest(scaler),
             "submitted_packet_sha256": [row["input_sha256"] for row in frames], "source_timestamps": timestamps,
             "stock_decoder_i420_sha256": decoders, "manifest_sha256": digest(manifest_path),
             "encoder_model_sha256": digest(obj / "Vav1_dc_gop1080"), "encoder_log_sha256": digest(trace)}
    (output / "result.json").write_text(json.dumps(model, indent=2) + "\n")
    planar.unlink()
    print(output / "result.json")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", required=True)
    parser.add_argument("--ffmpeg", required=True)
    args = parser.parse_args()
    capture(args.work, args.output, args.verilator, args.ffmpeg)
