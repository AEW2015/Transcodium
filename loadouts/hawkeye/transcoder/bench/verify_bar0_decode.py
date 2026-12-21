#!/usr/bin/env python3
"""Decode the verified BAR0 stream represented by the matching oracle bytes."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from farm_bar0_smoke import CODEC_FILES, digest, frame_paths, require


def verify(bundle, board_log, ffmpeg, ffprobe, dec265):
    manifest = json.loads((bundle / "manifest.json").read_text())
    persona = manifest["persona_id"]
    elementary_format = CODEC_FILES[persona][1]
    width, height = manifest["output_size"]
    frames = manifest["frames"]
    decoders = manifest["i420_sha256"]
    require(decoders, "the fixture is missing its stock-decoder hashes")
    transcript = board_log.read_text()
    require("HAWKEYE_BAR0_SMOKE_PASS" in transcript, "the BAR0 replay did not finish with exact output")
    observed = [json.loads(row) for row in re.findall(r"^FRAME_EXACT (.*)$", transcript, re.M)]
    require(len(observed) == len(frames), "the BAR0 replay did not match the entire fixture")

    with tempfile.TemporaryDirectory(prefix="hawkeye-bar0-decode-") as directory:
        capture = Path(directory) / f"verified.{elementary_format}"
        with capture.open("xb") as stream:
            for index, (frame, physical) in enumerate(zip(frames, observed, strict=True)):
                _, packet = frame_paths(bundle, persona, index)
                expected = {"sequence": index, "bytes": frame["output_bytes"], "sha256": frame["output_sha256"]}
                require(physical == expected and packet.stat().st_size == physical["bytes"] and
                        digest(packet) == physical["sha256"], f"output {index} differs from the board hash")
                with packet.open("rb") as source:
                    shutil.copyfileobj(source, stream)
        capture_hash = digest(capture)
        require(capture_hash == manifest["capture_sha256"], "the complete verified capture differs from the oracle")
        metadata = subprocess.check_output([
            ffprobe, "-v", "error", "-f", elementary_format, "-count_frames", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,pix_fmt,nb_read_frames", "-of", "json", str(capture),
        ], text=True)
        streams = json.loads(metadata)["streams"]
        require(streams == [{"width": width, "height": height, "pix_fmt": "yuv420p",
                             "nb_read_frames": str(len(frames))}], "stock decoder found unexpected dimensions or count")

        checks = {}
        for name, expected in decoders.items():
            if name == "libde265":
                require(dec265 is not None, "the HEVC oracle requires the dec265 executable")
                raw = Path(directory) / "libde265.i420"
                subprocess.run([dec265, "-q", "-t", "1", "-o", str(raw), str(capture)],
                               check=True, capture_output=True)
                require(raw.stat().st_size == len(frames) * width * height * 3 // 2,
                        "libde265 emitted an unexpected decoded byte count")
                actual = digest(raw)
            else:
                selector = [] if name == "ffmpeg" else ["-c:v", name]
                result = subprocess.check_output([
                    ffmpeg, "-nostdin", "-v", "error", "-xerror", *selector, "-f", elementary_format,
                    "-i", str(capture), "-map", "0:v:0", "-pix_fmt", "yuv420p", "-c:v", "rawvideo",
                    "-f", "hash", "-hash", "sha256", "-",
                ], text=True).strip()
                actual = result.removeprefix("SHA256=")
            require(actual == expected, f"{name} reconstruction differs from the oracle")
            checks[name] = actual
    return {"board_log_sha256": digest(board_log), "capture_sha256": capture_hash,
            "capture_bytes": sum(frame["output_bytes"] for frame in frames), "pictures": len(frames),
            "output_size": [width, height], "pixel_format": "yuv420p", "i420_sha256": checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("board_log", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--dec265")
    args = parser.parse_args()
    print(json.dumps(verify(args.bundle, args.board_log, args.ffmpeg, args.ffprobe, args.dec265), indent=2))


if __name__ == "__main__":
    main()
