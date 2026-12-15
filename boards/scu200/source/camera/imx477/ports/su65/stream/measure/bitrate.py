#!/usr/bin/env python3
"""Compare saved hardware G30 packets to all-intra Q80 on the same I420."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
PORTS = HERE.parents[2]
ORACLE = PORTS / "su65/quality90/model/oracle.py"
sys.path.insert(0, str(HERE.parent / "host"))
from pack import PREFIX, frame_header

FPS = 30
RAW = 1920 * 1088 * 3 // 2


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def hardware(ivf, count):
    """Return native packet sizes and the exact keyframe packets, excluding IVF."""
    sizes, keys = [], {}
    with ivf.open("rb") as src:
        header = struct.unpack("<4sHH4sHHIIII", src.read(32))
        if header[:6] != (b"DKIF", 0, 32, b"AV01", 1920, 1088) or header[8] != count:
            raise ValueError(f"Unexpected IVF header in {ivf}")
        for i in range(count):
            size, _ = struct.unpack("<IQ", src.read(12))
            packet = src.read(size)
            if len(packet) != size or packet.startswith(PREFIX) != (i % 30 == 0):
                raise ValueError(f"Invalid G30 packet at {i}")
            sizes.append(size)
            if i % 30 == 0:
                keys[i] = packet
        if src.read(1):
            raise ValueError("Extra IVF data")
    return sizes, keys


def intra_chunk(oracle, source, keys, first, count):
    # Every frame resets prediction and entropy state. Work in small groups
    # to limit disk space for the oracle's temporary reconstruction files.
    with TemporaryDirectory(dir=oracle.parent) as name:
        work = Path(name)
        visible = work / "visible.i420"
        with source.open("rb") as src, visible.open("wb") as dst:
            src.seek(first * RAW)
            for i in range(count):
                for divisor in (1, 2, 2):
                    dst.write(src.read(1920 * 1080 // (divisor**2)))
                    pad = 1920 * 8 // (divisor**2)
                    if src.read(pad) != b"\x80" * pad:
                        raise ValueError(f"Missing neutral pad at frame {first+i}")
        subprocess.run([oracle, "80", "--fixed-tile", work, visible, "1088", str(count)],
                       check=True, stdout=subprocess.DEVNULL)
        sizes = []
        for i in range(count):
            tile = (work / f"tile-{i}-0.bin").read_bytes()
            packet = frame_header(first+i, len(tile))[12:] + tile
            if first+i in keys and keys[first+i] != packet:
                raise ValueError(f"Keyframe {first+i} differs from hardware")
            sizes.append(len(packet))
        return sizes


def compare(directory, report_path, oracle, pool):
    report = json.loads(report_path.read_text())["result"]
    source, ivf = directory / "reference.i420", directory / "camera-fpga-av1.ivf"
    count = report["frames"]
    if not isinstance(count, int) or count < 1:
        raise ValueError("Expected at least one recorded frame")
    if source.stat().st_size != RAW * count or digest(ivf) != report["cadence"]["ivf_sha256"]:
        raise ValueError("Unexpected input size or IVF hash")
    check = pool.submit(digest, source)
    g30, keys = hardware(ivf, count)
    jobs = [pool.submit(intra_chunk, oracle, source, keys, first, min(30, count-first))
            for first in range(0, count, 30)]
    intra = [size for job in jobs for size in job.result()]
    if check.result() != report["reference_sha256"]:
        raise ValueError("Wrong raw input hash")
    scale = 8 * FPS / count / 1_000_000
    ratio = sum(intra) / sum(g30)
    return dict(frames=count,
                matching_keyframes=len(keys), g30_bytes=sum(g30), intra_bytes=sum(intra),
                g30_peak_bytes=max(g30), intra_peak_bytes=max(intra),
                g30_mbps=round(sum(g30)*scale, 6), intra_mbps=round(sum(intra)*scale, 6),
                delta_mbps=round((sum(intra)-sum(g30))*scale, 6),
                ratio=round(ratio, 6), increase_percent=round(100*(ratio-1), 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path,
                        help="Folder with reference.i420 and camera-fpga-av1.ivf")
    parser.add_argument("report", type=Path, help="Corresponding G30 result JSON")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    with TemporaryDirectory(prefix="stream-rate.") as name:
        oracle = Path(name) / "oracle"
        subprocess.run([sys.executable, "-B", ORACLE, "--period", "1", "--out", oracle],
                       check=True, stdout=sys.stderr)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            result = compare(args.recording, args.report, oracle, pool)
        print(json.dumps(dict(fps=FPS, qindex=80, bytes="native AV1 excluding IVF",
                              g30="saved hardware", intra="period-1 oracle",
                              oracle_sha256=digest(oracle), result=result), indent=2))


if __name__ == "__main__":
    main()
