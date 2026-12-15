#!/usr/bin/env python3
"""Validate SCU200 Q80 replay metadata, native packets and decoder output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

CAMERA = Path(__file__).resolve().parents[2]
FFMPEG = os.environ.get("SCU200_CAMERA_FFMPEG", "ffmpeg")
sys.dont_write_bytecode = True
sys.path.insert(0, str(CAMERA / "host"))
from score_fpga_av1 import IVF_FRAME, IVF_HEADER, validate_manifest, file_hash

RAW = 1920 * 1088 * 3 // 2


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def read_i420(path, count, width=1920, height=1088, visible=None):
    """Check plane sizes and all per-plane 0x80 padding as emitted by imx477_av1_source."""
    picture_size = width * height * 3 // 2
    require(path.stat().st_size == picture_size * count, "wrong I420 size")
    with path.open("rb") as stream:
        for frame in range(count):
            for name, divisor in zip("YUV", (1, 2, 2)):
                pitch, rows = width // divisor, height // divisor
                shown = min(height, 1080) // divisor
                data = stream.read(pitch * shown)
                padding = stream.read(pitch * (rows - shown))
                require(padding == b"\x80" * (pitch * (rows - shown)),
                        f"wrong {name} padding in frame {frame}")
                if visible:
                    # The existing libaom fixture uses a crop starting at (864,480).
                    full_pitch = 1920 // divisor
                    x, y = (0, 0) if height == 1088 else (864 // divisor, 480 // divisor)
                    plane = visible.read(full_pitch * (1080 // divisor))
                    expected = b"".join(plane[i*full_pitch+x:i*full_pitch+x+pitch] for i in range(y, y+shown))
                    require(data == expected, f"{name} plane mismatch at frame {frame}")
    if visible:
        require(not visible.read(1), "trailing visible I420")
    return file_hash(path)


def run(command):
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode:
        raise ValueError(f"FFmpeg failed: {result.stderr[-1500:]}")
    return result


def cam5_tile_bytes(packet, trace):
    # The fixed 1088-row profile has a temporal delimiter, an optional
    # sequence header, then OBU_FRAME. Use FFmpeg's parsed tile-group offset.
    require(packet[:2] == b"\x12\x00", "missing temporal delimiter")
    start = 15 if packet[2:4] == b"\x0a\x0b" else 2
    require(packet[start] == 0x32, "expected fixed OBU_FRAME")
    offsets = re.findall(r"\] +(\d+) +tile_start_and_end_present_flag +0 = 0", trace)
    require(len(offsets) == 1 and int(offsets[0]) % 8 == 0 and
            re.search(r"tile_size_bytes_minus1 +10 = 2", trace), "unexpected tile header")
    group = start + int(offsets[0]) // 8
    require(packet[group:group+1] == b"\x00", "bad tile group")
    left = int.from_bytes(packet[group+1:group+4], "little") + 1
    right = len(packet) - group - 4 - left
    require(right > 0, "invalid right tile size")
    return left, right


def validate_ivf(path, width, height, timestamps, sizes, clock, ffmpeg, tiles=None):
    packets = []
    with path.open("rb") as stream:
        expected = IVF_HEADER.pack(b"DKIF", 0, 32, b"AV01", width, height, clock, 1, len(sizes), 0)
        require(stream.read(32) == expected, "IVF header mismatch")
        for i, (pts, size) in enumerate(zip(timestamps, sizes, strict=True)):
            require(size > 0 and stream.read(12) == IVF_FRAME.pack(size, pts), f"bad IVF metadata at {i}")
            packet = stream.read(size)
            require(len(packet) == size, f"truncated AV1 packet at {i}")
            packets.append(sha(packet))
        require(not stream.read(1), "trailing IVF data")

    cmd = [ffmpeg, "-nostdin", "-xerror", "-f", "ivf"]
    trace = run(cmd + ["-v", "info", "-i", str(path), "-map", "0:v", "-c:v", "copy",
                       "-bsf:v", "trace_headers", "-f", "null", "-"]).stderr
    sections = re.split(r"\] Packet: ", trace)[1:]
    require(len(sections) == len(sizes), "trace packet count mismatch")
    for i, section in enumerate(sections):
        require(re.findall(r"\bbase_q_idx\s+[01]+ = (\d+)", section) == ["80"], f"wrong Q80 header at {i}")
        if height == 1088:
            for field, expected in (("render_width_minus_1", "1919"), ("render_height_minus_1", "1079")):
                require(re.findall(rf"\b{field}\s+[01]+ = (\d+)", section) == [expected],
                        f"bad AV1 render size at {i}")
    if tiles is not None:
        with path.open("rb") as stream:
            stream.seek(32)
            for size, section in zip(sizes, sections, strict=True):
                stream.seek(12, 1)
                tiles.append(cam5_tile_bytes(stream.read(size), section))
    output = run(cmd + ["-v", "error", "-threads", "2", "-c:v", "libdav1d", "-i", str(path),
                        "-map", "0:v", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
                        "-enc_time_base", "demux", "-f", "framehash", "-hash", "sha256", "-"]).stdout
    require(f"#dimensions 0: {width}x{height}\n" in output and f"#tb 0: 1/{clock}\n" in output,
            "decoder geometry or timebase differs")
    decoded = []
    for line in output.splitlines():
        if line.startswith("#"):
            continue
        _, _, pts, _, size, digest = (v.strip() for v in line.split(","))
        i = len(decoded)
        require(i < len(sizes) and int(pts) == timestamps[i] and int(size) == width*height*3//2,
                f"decoder count, timestamp or size mismatch at {i}")
        decoded.append(digest)
    require(len(decoded) == len(sizes), "decoder picture count mismatch")
    return dict(ivf_sha256=file_hash(path), q80_headers=len(sections), decoded=len(decoded),
                packet_sha256=packets, picture_sha256=decoded, peak_packet_bytes=max(sizes),
                av1_bytes=sum(sizes), av1_mbps_at_30fps=240*sum(sizes)/len(sizes)/1e6)


def simulation(width, height, ffmpeg):
    with Path("visible.i420").open("rb") as visible:
        digest = read_i420(Path("crop.i420"), 3, width, height, visible)
    sizes, reconstruction = [], []
    wrapper = Path("rtl/prores_av1_fixed_axi.sv")
    count = 1 if wrapper.exists() and ".TILE_SPLIT(WIDTH)" in wrapper.read_text() else 2
    path = Path("rtl.ivf")
    inputs = sorted(Path("rtl").glob("*.sv")) + [Path(f) for f in
             ("fixed-cdfs.hex", "quant.txt", "crop.i420", "tile-recon.i420", "run-xsim.sh")]
    hashes = Path("simulation-inputs.sha256")
    hashes.write_text("".join(f"{file_hash(f)}  {f}\n" for f in inputs))
    with path.open("wb") as ivf, Path("tile-recon.i420").open("rb") as oracle:
        ivf.write(IVF_HEADER.pack(b"DKIF", 0, 32, b"AV01", width, height, 30, 1, 3, 0))
        for frame in range(3):
            packet = Path(f"rtl-{frame}.obu").read_bytes()
            parts = [Path(f"tile-{frame}-{i}.bin").read_bytes() for i in range(count)]
            size_prefix = (len(parts[0])-1).to_bytes(3, "little") if count == 2 else b""
            require(all(parts) and packet.endswith(size_prefix + b"".join(parts)),
                    f"RTL tile mismatch in frame {frame}")
            ivf.write(IVF_FRAME.pack(len(packet), frame))
            ivf.write(packet)
            sizes.append(len(packet))
            reconstruction.append(sha(oracle.read(width*height*3//2)))
        require(not oracle.read(1), "trailing oracle pictures")
    report = validate_ivf(path, width, height, [0, 1, 2], sizes, 30, ffmpeg)
    require(reconstruction == report["picture_sha256"], "libdav1d differs from reconstructed LAST")
    log = Path("xsim.log").read_text()
    schedule = [dict((key, int(value)) for key, value in re.findall(r"(\w+)=(\d+)", row))
                for row in log.splitlines() if row.startswith("AV1_FIXED_TILE_SCHEDULE ")]
    bus = re.findall(r"AXI_BEATS read=(\d+) write=(\d+)", log)
    require(len(schedule) == 3 and "AV1_FIXED_PICTURE_PASS frames=3 " in log, "missing RTL pass")
    if (width, height) == (1920, 1088):
        # Input-only schema accepted by camera_quality_capture.load_reference.
        # A simulated fixture has neither a programmed PDI nor camera timestamps.
        metadata = dict(schema_version=1, pixel_format="yuv420p", clip_id="decoded-replay-" + digest[:12],
                        split="tuning", coded_width=1920, visible_width=1920, coded_height=1088,
                        visible_height=1080, fps=dict(numerator=30, denominator=1),
                        color=dict(matrix="bt709", range="limited"), reference_path="crop.i420",
                        reference_sha256=digest, origin="decoded IVF with per-plane padding restored",
                        frames=[dict(frame_id=i, reference_frame_id=i, av1_frame_id=i,
                                     pts=i, reference_offset=i*RAW) for i in range(3)])
        Path("reference-manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return dict(evidence="SCU200 XSim", geometry=[width, height], i420_sha256=digest,
                inputs_sha256=file_hash(hashes), oracle_tiles_matched=3*count,
                oracle_reconstructions_matched=3, schedule=schedule,
                cumulative_axi_read_write_beats=[[int(r), int(w)] for r, w in bus], **report)


def capture(manifest, ffmpeg):
    data = json.loads(manifest.read_text())
    rows = data["frames"]
    require(rows, "empty manifest")
    if data["schema_version"] == 1:
        _, raw, ivf, rate, _, _ = validate_manifest(manifest)
        require(rate == 30 and data["qindex"] == 80 and
                [data[k] for k in ("coded_width", "coded_height", "visible_width", "visible_height")] ==
                [1920, 1088, 1920, 1080], "expected camera Q80 profile")
        clock = 30
        if data.get("capture_clock") == "sensor":
            for index, row in enumerate(rows):
                require(row["sensor_frame_id"] == rows[0]["sensor_frame_id"] + index and
                        (index == 0 or row["capture_timestamp"] > rows[index-1]["capture_timestamp"]),
                        f"sensor metadata mismatch at {index}")
    else:
        require(data["schema_version"] == 2 and data["capture_clock"] == "sensor", "unexpected schema")
        require(data["av1_recorded_frames"] == len(rows), "partial recording")
        ivf = manifest.parent / data["av1_path"]
        raw = manifest.parent / data["reference_path"] if data["reference_path"] else None
        clock = rows[0]["capture_timestamp_hz"]
        require(clock > 0 and data["time_base"] == [1, clock], "unexpected clock")
        for i, row in enumerate(rows):
            require(row["av1_recorded"] and row["epoch"] == rows[0]["epoch"] and
                    row["capture_timestamp_hz"] == clock and
                    row["pts"] == row["capture_timestamp"] - rows[0]["capture_timestamp"] and
                    row["reference_offset"] == (i*RAW if raw else None), f"camera metadata mismatch at {i}")
    for i, row in enumerate(rows):
        require(row["frame_id"] == rows[0]["frame_id"] + i and (i == 0 or row["pts"] > rows[i-1]["pts"]),
                f"nonconsecutive ID or timestamp regression at {i}")
    digest = read_i420(raw, len(rows)) if raw else None
    require(data.get("reference_sha256", digest) == digest, "I420 digest mismatch")
    pts = [r["pts"] for r in rows]
    report = validate_ivf(ivf, 1920, 1088, pts, [r["av1_packet_bytes"] for r in rows], clock, ffmpeg)
    return dict(i420_sha256=digest, manifest_sha256=file_hash(manifest),
                first_id=rows[0]["frame_id"], last_id=rows[-1]["frame_id"],
                pts_fps=(len(pts)-1)*clock/(pts[-1]-pts[0]) if len(pts) > 1 else None, **report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sim = sub.add_parser("simulation", help="check XSim against the libaom oracle in this directory")
    sim.add_argument("width", type=int)
    sim.add_argument("height", type=int)
    cap = sub.add_parser("capture", help="check a schema 1 replay or sensor-timed schema 2 recording")
    cap.add_argument("manifest", type=Path)
    source = cap.add_mutually_exclusive_group()
    source.add_argument("--compare", type=Path, help="control manifest with the same retained raw input")
    source.add_argument("--expected", type=Path, help="compare with an XSim result.json or capture report")
    for p in (sim, cap):
        p.add_argument("--ffmpeg", default=FFMPEG)
    args = parser.parse_args()
    try:
        if args.action == "simulation":
            result = simulation(args.width, args.height, args.ffmpeg)
        else:
            result = capture(args.manifest, args.ffmpeg)
            if args.compare or args.expected:
                control = (capture(args.compare, args.ffmpeg) if args.compare else
                           json.loads(args.expected.read_text()))
                require(control["i420_sha256"] and control["i420_sha256"] == result["i420_sha256"],
                        "comparison requires identical retained padded I420 inputs")
                require(result["picture_sha256"] == control["picture_sha256"], "decoded pixels differ")
                result["packet_match"] = result["packet_sha256"] == control["packet_sha256"]
                result["pixel_match"] = True
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
