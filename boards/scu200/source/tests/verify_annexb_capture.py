"""Check H.264 or HEVC DMA completions and exact stock-decoder reconstruction."""

import argparse
import csv
import json
from pathlib import Path
import subprocess

from fixtures import FFMPEG
from verify import capture_metrics, require_equal


def verify_capture(directory, manifest_path, reconstruction, width, height):
    run = json.loads((directory / "run.json").read_text())
    manifest = json.loads(manifest_path.read_text())
    codec = run["output_codec"]
    if codec not in ("h264", "hevc") or manifest.get("output_codec") != codec:
        raise ValueError("capture and input manifest must agree on H.264 or HEVC output")
    name = f"capture.{codec}"
    units = manifest["access_units"]
    if (run["output_file"] != name or run["input_sha256"] != manifest["input_sha256"]
            or run["time_base"] != manifest["time_base"] or run["source_frames"] != len(units)
            or run["input_codec"] != manifest.get("input_codec", "hevc")):
        raise ValueError("capture metadata differs from the source manifest")
    path = directory / name
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-f", codec, "-select_streams", "v:0", "-show_packets",
        "-show_entries", "stream=codec_name,width,height,pix_fmt:packet=flags",
        "-of", "json", str(path),
    ]))
    stream, = probe["streams"]
    if (stream["codec_name"], stream["width"], stream["height"], stream["pix_fmt"]) != (
            codec, width, height, "yuv420p"):
        raise ValueError("decoded format differs from the declared 8-bit 4:2:0 picture")
    frames = run["frames"]
    frame_size = width * height * 3 // 2
    if len(probe["packets"]) != frames or reconstruction.stat().st_size != frames * frame_size:
        raise ValueError("packet or reconstruction count differs from the capture")
    timestamps = [{"pts": run["first_pts"] + index} for index in range(frames)]
    timing_path = directory / "packets.csv"
    timing = capture_metrics(timing_path, timestamps, path.stat().st_size, units,
                             pace_fps=run.get("pace_fps") or 30)
    with timing_path.open(newline="") as stream:
        records = list(csv.DictReader(stream))
    require_equal([bool(int(row["flags"]) & 1) for row in records],
                  ["K" in packet["flags"] for packet in probe["packets"]], "output keyframe flags")
    sizes = [int(row["output_bytes"]) for row in records]
    if max(sizes) > run["output_capacity"]:
        raise ValueError("capture exceeds the device result slot")
    # Annex B parsers can attach an extra leading zero to a neighboring packet.
    # Check the access-unit boundaries and sizes reported by DMA.
    with path.open("rb") as bitstream:
        offset = 0
        for index, size in enumerate(sizes):
            bitstream.seek(offset)
            if not bitstream.read(min(size, 4)).startswith((b"\0\0\1", b"\0\0\0\1")):
                raise ValueError(f"capture has no Annex B start code at picture {index}")
            offset += size
    if run["paced"] != ("max_submit_lateness_ms" in timing):
        raise ValueError("capture pace metadata differs from the completion trace")
    if run["paced"]:
        delays = [int(row["complete_ns"]) - int(row["deadline_ns"]) for row in records]
        timing["max_release_to_output_ms"] = max(delays) / 1_000_000
        timing["deadline_misses_100ms"] = sum(delay > 100_000_000 for delay in delays)

    command = FFMPEG + ["-v", "error", "-threads", "1", "-c:v", codec, "-f", codec,
                        "-i", str(path), "-map", "0:v:0", "-pix_fmt", "yuv420p",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    with reconstruction.open("rb") as expected, subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        try:
            for index in range(frames):
                frame = expected.read(frame_size)
                if len(frame) != frame_size or decoder.stdout.read(frame_size) != frame:
                    raise ValueError(f"stock reconstruction differs at picture {index}")
            if decoder.stdout.read(1) or decoder.wait():
                raise ValueError("stock decoder emitted extra data or failed")
        finally:
            if decoder.poll() is None:
                decoder.kill()

    return {
        "codec": codec,
        "frames": frames,
        "visible_geometry": [width, height],
        "exact_decoded_samples": frames * frame_size,
        "largest_access_unit_bytes": max(sizes),
        "timing": timing,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("reconstruction", type=Path, help="full capture oracle as planar 8-bit I420")
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    args = parser.parse_args()
    if min(args.width, args.height) <= 0 or args.width % 2 or args.height % 2:
        parser.error("8-bit 4:2:0 requires positive, even dimensions")
    try:
        result = verify_capture(args.capture, args.manifest, args.reconstruction, args.width, args.height)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
