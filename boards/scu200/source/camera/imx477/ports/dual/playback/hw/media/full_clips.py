#!/usr/bin/env python3
"""Read an untrimmed 30 Hz source for SCU200 LPDDR playback, one frame at a time."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

HERE = Path(__file__).resolve().parent
PLAYBACK = HERE.parents[1]
SOURCE = PLAYBACK.parents[2] / "build/ddr-playback/source"
MANIFEST = json.loads((PLAYBACK / "clips.json").read_text())
EXPECTED = json.loads((HERE / "full_clips.json").read_text())
FRAME_COUNTS = {name: clip["frames"] for name, clip in EXPECTED.items()}
FRAME_BYTES = {"i420": 3_110_400, "padded": 3_133_440, "yuyv": 4_147_200}
# Same PTS conversion, range, chroma and resize as prepare.py, without trim.
FILTER = "fps=30,scale=1920:1080:flags=lanczos:out_range=tv,format=yuv420p"
PAD_Y = bytes([128]) * (1920 * 8)
PAD_UV = bytes([128]) * (960 * 4)


def _decode(name, directory):
    clip = MANIFEST[name]
    src = Path(directory) / clip["filename"]
    with src.open("rb") as f:
        if (src.stat().st_size != clip["bytes"] or
                hashlib.file_digest(f, "sha256").hexdigest() != clip["sha256"]):
            raise ValueError(f"{src} does not match clips.json")
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror", "-threads", "3",
           "-i", str(src), "-an", "-filter_threads", "2", "-vf", FILTER,
           "-fps_mode", "passthrough", "-threads", "1", "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            for i in range(FRAME_COUNTS[name]):
                data = proc.stdout.read(FRAME_BYTES["i420"])
                if len(data) != FRAME_BYTES["i420"]:
                    raise RuntimeError(f"{name} truncated at frame {i}, got {len(data)} bytes")
                yield data
            if proc.stdout.read(1):
                raise RuntimeError(f"{name} longer than {FRAME_COUNTS[name]} frames")
            if proc.wait():
                raise RuntimeError(f"{name} ffmpeg failed with status {proc.returncode}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def _padded(data):
    p = memoryview(data)
    return b"".join((p[:2073600], PAD_Y, p[2073600:2592000], PAD_UV, p[2592000:], PAD_UV))


def _pack(data, buf):
    pixels = np.frombuffer(data, dtype="u1")
    buf[:, :, 0::2] = pixels[:2073600].reshape(1080, 960, 2)
    u, v = pixels[2073600:].reshape(2, 540, 960)
    buf[0::2, :, 1] = buf[1::2, :, 1] = u
    buf[0::2, :, 3] = buf[1::2, :, 3] = v
    return buf.tobytes()


def _layouts(name, directory, layouts):
    if name not in FRAME_COUNTS or any(key not in FRAME_BYTES for key in layouts):
        raise ValueError(f"Invalid clip {name!r} or layouts {layouts!r}")
    buf = np.empty((1080, 960, 4), dtype="u1") if "yuyv" in layouts else None
    digests = {key: hashlib.sha256() for key in layouts}
    for index, data in enumerate(_decode(name, directory)):
        output = {"i420": data}
        if "padded" in layouts:
            output["padded"] = _padded(data)
        if "yuyv" in layouts:
            output["yuyv"] = _pack(data, buf)
            if index in (0, FRAME_COUNTS[name] - 1):
                key = "first_yuyv" if index == 0 else "last_yuyv"
                if hashlib.sha256(output["yuyv"]).hexdigest() != EXPECTED[name][key]:
                    raise RuntimeError(f"{name} {key} SHA-256 mismatch")
        for key, digest in digests.items():
            digest.update(output[key])
        yield tuple(output[key] for key in layouts)
    for key, digest in digests.items():
        if digest.hexdigest() != EXPECTED[name][key]:
            raise RuntimeError(f"{name} {key} SHA-256 mismatch")


def iter_frames(name, *, directory=SOURCE, layout="yuyv"):
    """Yield immutable DMA frames. Exhaust the iterator to verify count, EOF and SHA-256."""
    for frame, in _layouts(name, directory, (layout,)):
        yield frame


def iter_pairs(name, *, directory=SOURCE, padded=True):
    """Yield (I420 reference, YUYV upload) bytes together from the same decoded frame."""
    yield from _layouts(name, directory, ("padded" if padded else "i420", "yuyv"))


def check(name, directory=SOURCE):
    """Verify full layouts plus all 120-frame windows shared with RTL tests, in one pass."""
    windows = {key: (test, hashlib.sha256(), hashlib.sha256())
               for key, test in MANIFEST["tests"].items() if test["clip"] == name}
    frames = _layouts(name, directory, ("i420", "padded", "yuyv"))
    for index, (_, padded, packed) in enumerate(frames):
        for test, raw, ddr in windows.values():
            if test["start"] <= index < test["start"] + test["frames"]:
                raw.update(padded)
                ddr.update(packed)
    for key, (test, raw, ddr) in windows.items():
        if raw.hexdigest() != test["raw_sha256"] or ddr.hexdigest() != test["ddr_sha256"]:
            raise RuntimeError(f"{key} differs from the RTL test fixture")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=SOURCE)
    parser.add_argument("--layout", choices=FRAME_BYTES, default="yuyv")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stream", choices=FRAME_COUNTS, help="write one full binary clip to stdout")
    mode.add_argument("--benchmark", action="store_true", help="time the selected layout, discarding data")
    mode.add_argument("--pairs", action="store_true", help="time padded I420 + packed YUYV pairs")
    args = parser.parse_args()
    if args.stream and sys.stdout.isatty():
        parser.error("pipe the binary output to a consumer")
    for name in [args.stream] if args.stream else FRAME_COUNTS:
        start = time.perf_counter()
        timing = {}
        if args.benchmark or args.stream or args.pairs:
            mode_name = "pairs" if args.pairs else args.layout
            frames = (iter_pairs(name, directory=args.directory) if args.pairs else
                      iter_frames(name, directory=args.directory, layout=args.layout))
            maximum, overruns = 0.0, 0
            for index, data in enumerate(frames):
                now = time.perf_counter()
                if not index:
                    timing["first_ms"] = round(1000 * (now - start), 2)
                else:
                    maximum = max(maximum, now - previous)
                    overruns += now - previous > 1 / 30
                previous = now
                if args.stream:
                    sys.stdout.buffer.write(data)
            if args.stream:
                sys.stdout.buffer.flush()
            timing.update(max_gap_ms=round(1000 * maximum, 2), gaps_over_1_frame=overruns)
        else:
            mode_name = "verify_all"
            check(name, args.directory)
        elapsed = time.perf_counter() - start
        n = FRAME_COUNTS[name]
        print(json.dumps(dict(clip=name, frames=n, seconds=round(elapsed, 3),
                              fps=round(n / elapsed, 2),
                              mode=mode_name, **timing)),
              file=sys.stderr)


if __name__ == "__main__":
    main()
