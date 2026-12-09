"""Prepare and verify the PCIe diagnostic for sample-preserving ProRes decode."""

import argparse
import csv
import json
import os
from pathlib import Path
import struct
import time

from capture import Codec, queued_results

GEOMETRY = ((1920, 1080), (960, 540), (960, 540))
REPORT = struct.Struct("<4s11I")
WORD = struct.Struct("<I")
FRAME_BYTES = sum(width * height for width, height in GEOMETRY)
INPUT_FORMAT = int.from_bytes(b"pqd1", "little")
MASK = (1 << 32) - 1


def samples_digest(picture):
    result = []
    offset = 0
    for width, height in GEOMETRY:
        plane = picture[offset:offset + width * height]
        if len(plane) != width * height:
            raise ValueError("Short I420 picture")
        total, weighted = 0, 0
        for y in range(height):
            row = plane[y * width:(y + 1) * width]
            for index, (word,) in enumerate(WORD.iter_unpack(row)):
                total += word
                weighted += word * (2 * ((y << 11) | (index * 4)) + 1)
        result.extend((width * height // 4, total & MASK, weighted & MASK))
        offset += width * height
    return result


def prepare(fixture, output):
    files = ("packet-0.icpf", "reject.icpf", "packet-1.icpf", "packet-2.icpf")
    sources = (0, None, 1, 2)
    reference = (fixture / "reference.i420").read_bytes()
    if len(reference) != 3 * FRAME_BYTES:
        raise ValueError("Expected three complete stock-decoded I420 pictures")
    output.mkdir(parents=True, exist_ok=True)
    with (output / "frames.csv").open("w", newline="") as stats, (output / "expected.dat").open("wb") as expected:
        writer = csv.writer(stats)
        writer.writerow(("index", "input_bytes", "output_bytes", "input_cycle", "keyframe", "reserved0", "reserved1"))
        for index, (name, source) in enumerate(zip(files, sources)):
            source_path = (fixture / name).resolve(strict=True)
            link = output / f"input-{index}.bin"
            if not link.exists():
                link.symlink_to(source_path)
            if not link.samefile(source_path):
                raise ValueError(f"{link} points to another picture")
            values = [0] * 9 if source is None else samples_digest(
                reference[source * FRAME_BYTES:(source + 1) * FRAME_BYTES]
            )
            expected.write(REPORT.pack(b"PQD1", int(source is None), 0, *values))
            writer.writerow((index, link.stat().st_size, REPORT.size, 0, 1, 0, 0))


def verify(expected, capture):
    if not expected or len(capture) != len(expected) or len(capture) % REPORT.size:
        raise ValueError("Invalid diagnostic report count")
    rows = []
    for index, (gold, actual) in enumerate(zip(REPORT.iter_unpack(expected), REPORT.iter_unpack(capture))):
        if actual[:2] != gold[:2] or (not actual[1] and actual[2] <= 0) or actual[3:] != gold[3:]:
            raise ValueError(f"Picture {index} diagnostic mismatch. Expected {gold}, got {actual}")
        rows.append(dict(frame=index, rejected=bool(actual[1]), codec_cycles=actual[2],
                         plane_words=list(actual[3::3]), sum=list(actual[4::3]),
                         position_sum=list(actual[5::3])))
    return rows


def native(device, fixture, output, paced_frames=None):
    expected = (fixture / "expected.dat").read_bytes()
    offset = 0
    units, packets, active_reports = [], [], []
    for index, report in enumerate(REPORT.iter_unpack(expected)):
        if paced_frames is not None and report[1]:
            continue
        payload = (fixture / f"input-{index}.bin").read_bytes()
        units.append(dict(offset=offset, size=len(payload), keyframe=True))
        packets.append(payload)
        active_reports.append(REPORT.pack(*report))
        offset += len(payload)
    if not units or (paced_frames is not None and not 2 <= paced_frames <= 10000):
        raise ValueError("Invalid diagnostic playlist or paced frame count")
    count = len(units) if paced_frames is None else paced_frames
    expected = b"".join(active_reports[index % len(units)] for index in range(count))
    rate = None if paced_frames is None else 30
    output.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(device, os.O_RDWR | os.O_CLOEXEC)
    try:
        codec = Codec(descriptor)
        if codec.signature != 0x53435003 or codec.input_format != INPUT_FORMAT:
            raise ValueError("Load the ProRes quality diagnostic image before submitting packets")
        codec.reset()
        captures, timing = [], []
        start = time.monotonic_ns()
        for tag, _, release, _, submitted, _, _, complete, job, report in queued_results(
            codec, units, b"".join(packets), count, 0, start, rate
        ):
            if ((job.status & 7) != 2 or job.error_code or job.result_tag != tag or
                    job.result_pts != tag or not (job.flags & 1) or job.output_bytes != REPORT.size):
                raise RuntimeError(f"Invalid DMA completion for picture {tag}")
            captures.append(report)
            result = dict(pcie_cycles=job.cycles, completion_ns=complete-start,
                          submit_to_reap_ms=(complete - submitted) / 1e6)
            if rate:
                result["release_to_reap_ms"] = (complete - release) / 1e6
            timing.append(result)
        data = b"".join(captures)
        (output / "reports.dat").write_bytes(data)
        rows = verify(expected, data)
        for row, metadata in zip(rows, timing):
            row.update(metadata)
        (output / "verification.json").write_text(json.dumps(rows, indent=2) + "\n")
        if rate:
            first = min(2, count - 2)
            elapsed = rows[-1]["completion_ns"] - rows[first]["completion_ns"]
            latency = [row["release_to_reap_ms"] for row in rows]
            summary = dict(offered_fps=rate, sustained_fps=(count - first - 1) * 1e9 / elapsed,
                           peak_release_to_reap_ms=max(latency), missed_100ms=sum(v > 100 for v in latency))
            (output / "cadence.json").write_text(json.dumps(summary, indent=2) + "\n")
            print(json.dumps(summary))
    finally:
        os.close(descriptor)
    print(f"PRORES_QUALITY_NATIVE_PASS reports={len(rows)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    for command, names in (("prepare", ("fixture", "output")), ("verify", ("expected", "capture")),
                           ("native", ("device", "fixture", "output"))):
        action = actions.add_parser(command)
        for name in names:
            action.add_argument(name, type=Path)
        if command == "native":
            action.add_argument("--paced-frames", type=int, help="loop valid pictures at 30 fps")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.fixture, args.output)
    elif args.command == "verify":
        for row in verify(args.expected.read_bytes(), args.capture.read_bytes()):
            print(json.dumps(row))
        print("PRORES_QUALITY_REPORTS_PASS")
    else:
        native(args.device, args.fixture, args.output, args.paced_frames)


if __name__ == "__main__":
    main()
