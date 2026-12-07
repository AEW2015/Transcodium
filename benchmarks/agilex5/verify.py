"""Verify the synthetic HEVC input and the captured Agilex 5 AV1 output."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zlib


FIXTURES = Path(__file__).resolve().parent / "fixtures"


def check(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: observed {actual}, expected {expected}")


def verify_decode(ffmpeg, path, decoder, manifest, write_picture=None):
    hevc = decoder == "hevc"
    width, height = (3840, 2160) if hevc else (1920, 1080)
    size = width * height * 3 // 2
    clip = hashlib.sha256()
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", decoder,
               "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
               "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        with process.stdout as pixels:
            for index, frame in enumerate(manifest["frames"]):
                picture = pixels.read(size)
                label = f"{decoder} frame {index}"
                check(len(picture), size, f"{label} bytes")
                if hevc:
                    check(f"{zlib.crc32(picture):08x}", frame["input_i420_crc32"], label)
                else:
                    check(hashlib.sha256(picture).hexdigest(), frame["output_i420_sha256"], label)
                    clip.update(picture)
                if write_picture:
                    write_picture(picture)
            check(pixels.read(1), b"", f"{decoder} end of stream")
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)
    if not hevc:
        check(clip.hexdigest(), manifest["output_i420_sha256"], f"{decoder} complete reconstruction")
    print(f"{decoder}: verified {len(manifest['frames'])} decoded {width}x{height} pictures")


def verify_fixture():
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    frames = manifest["frames"]
    source = FIXTURES / "spatial-15.hevc"
    capture = FIXTURES / "spatial-15.obu"
    hevc, av1 = source.read_bytes(), capture.read_bytes()
    check(len(frames), 15, "fixture frame count")
    check(hashlib.sha256(hevc).hexdigest(), manifest["input_sha256"], "HEVC input")
    check(hashlib.sha256(av1).hexdigest(), manifest["board_output_sha256"], "captured AV1 output")
    offset = 0
    for index, frame in enumerate(frames):
        end = offset + frame["input_bytes"]
        check(hashlib.sha256(hevc[offset:end]).hexdigest(), frame["input_sha256"], f"HEVC access unit {index}")
        offset = end
    check(offset, len(hevc), "HEVC access unit lengths")
    check(sum(frame["output_bytes"] for frame in frames), len(av1), "AV1 picture lengths")
    print(f"Verified {len(frames)} HEVC access units and {len(av1):,} captured AV1 bytes")
    return source, capture, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", metavar="BINARY", help="also decode HEVC and verify AV1 with dav1d and libaom")
    args = parser.parse_args()
    source, capture, manifest = verify_fixture()
    if args.ffmpeg:
        verify_decode(args.ffmpeg, source, "hevc", manifest)
        for decoder in ("libdav1d", "libaom-av1"):
            verify_decode(args.ffmpeg, capture, decoder, manifest)


if __name__ == "__main__":
    main()
