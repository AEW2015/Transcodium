"""Recheck Agilex 5 benchmark excerpts with Python 3. Standard library only."""

import argparse
from bisect import bisect_right
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import zlib


HERE = Path(__file__).resolve().parent
NS = 1_000_000_000


def check(observed, expected, label):
    if observed != expected:
        raise ValueError(f"{label}: observed {observed}, expected {expected}")


def verify_paced(name, run, sample, input_size, pictures_per_loop):
    cadence = run["cadence"]
    offsets = gzip.decompress((HERE / run["completion_offsets_ns"]).read_bytes())
    check(hashlib.sha256(offsets).hexdigest(), run["completion_offsets_text_sha256"], f"{name} timing trace")
    completed = [int(line) for line in offsets.splitlines()]
    frames = cadence["frames"]
    loops = run["fixture_repetitions"]
    check(len(completed), frames, f"{name} completions")
    check(pictures_per_loop * loops, frames, f"{name} fixture repetitions")
    if completed[0] < 0 or any(a >= b for a, b in zip(completed, completed[1:])):
        raise ValueError(f"{name}: completions must be strictly increasing")
    check(input_size * loops, cadence["input_bytes"], f"{name} input bytes")
    check(len(sample) * loops, cadence["output_bytes"], f"{name} output bytes")
    digest = hashlib.sha256()
    for _ in range(loops):
        digest.update(sample)
    check(digest.hexdigest(), cadence["obu_sha256"], f"{name} capture SHA-256")

    releases = [index * NS // 30 for index in range(frames)]
    deadlines = releases[1:] + [frames * NS // 30]
    margins = [deadline - end for deadline, end in zip(deadlines, completed)]
    warmup = cadence["warmup_frames_excluded"]
    first, last = completed[warmup], completed[-1]
    fps = (frames - warmup - 1) * NS / (last - first)
    backlog = max(bisect_right(releases, completed[i]) - i - 1 for i in range(warmup, frames))
    check(fps, cadence["steady_completion_fps"], f"{name} steady fps")
    check(frames * NS / last, cadence["host_fps_through_drain"], f"{name} drain fps")
    check(sum(margin < 0 for margin in margins), cadence["paced_deadline_misses"], f"{name} misses")
    check(min(margins) / 1e6, cadence["paced_deadline_min_margin_ms"], f"{name} worst margin")
    check((last - frames * NS / 30) / 1e6, cadence["drain_overrun_ms"], f"{name} overrun")
    check(backlog, cadence["scheduled_uncompleted_max_frames"], f"{name} backlog")
    print(f"{name}: {frames} frames, {fps:.9f} steady fps, {cadence['paced_deadline_misses']} missed deadlines")


def verify_sources(records, work):
    receipts = [records["synthetic_fixture"]["receipt"]]
    for group in ("hardware", "rtl_simulation"):
        for run in records[group].values():
            for field in ("receipt", "cadence_receipt", "completion_source", "fixture_receipt", "unit_receipt"):
                if field in run:
                    receipts.append(run[field])
    for receipt in receipts:
        path = work / receipt["path"]
        check(hashlib.sha256(path.read_bytes()).hexdigest(), receipt["sha256"], receipt["path"])
    for name, run in records["hardware"].items():
        if "completion_source" in run:
            with (work / run["completion_source"]["path"]).open(newline="") as source:
                rows = list(csv.DictReader(source))
            epoch = int(rows[0]["scheduled_ns"])
            digest = hashlib.sha256()
            for row in rows:
                offset = int(row["complete_ns"]) - epoch
                digest.update(f"{offset}\n".encode("ascii"))
            check(digest.hexdigest(), run["completion_offsets_text_sha256"], f"{name} original host timings")
    print(f"Verified {len(receipts)} lab source receipts and completion logs")


def verify_reconstruction(ffmpeg, path, decoder, frames, expected_clip_hash=None):
    is_input = decoder == "hevc"
    width, height = (3840, 2160) if is_input else (1920, 1080)
    luma = width * height
    frame_size = luma * 3 // 2
    clip = hashlib.sha256()
    command = [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", decoder,
               "-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
               "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        try:
            for index, frame in enumerate(frames):
                pixels = process.stdout.read(frame_size)
                label = f"{decoder} frame {index}"
                check(len(pixels), frame_size, f"{label} bytes")
                if is_input:
                    check(f"{zlib.crc32(pixels):08x}", frame["input_i420_crc32"], label)
                else:
                    clip.update(pixels)
                    check(hashlib.sha256(pixels).hexdigest(), frame["output_i420_sha256"], label)
                    image = memoryview(pixels)
                    split = luma + luma // 4
                    planes = {"y": image[:luma], "cb": image[luma:split], "cr": image[split:]}
                    for plane, samples in planes.items():
                        check(hashlib.sha256(samples).hexdigest(), frame["output_i420_planes_sha256"][plane],
                              f"{label} {plane}")
            check(process.stdout.read(1), b"", f"{decoder} end of stream")
        finally:
            process.stdout.close()
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)
    if expected_clip_hash is not None:
        check(clip.hexdigest(), expected_clip_hash, f"{decoder} complete reconstruction")
    print(f"{decoder}: verified {len(frames)} {width}x{height} pictures")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", metavar="BINARY", help="also decode the HEVC input and verify AV1 with dav1d and libaom")
    parser.add_argument("--lab-work", type=Path, help="optional original lab work/ tree for source SHA-256 checks")
    args = parser.parse_args()
    records = json.loads((HERE / "native-captures.json").read_text())
    fixture = records["synthetic_fixture"]
    manifest = json.loads((HERE / "fixtures/manifest.json").read_text())
    frames = manifest["frames"]
    check(len(frames), fixture["unique_pictures"], "fixture frame count")
    sample_path = HERE / fixture["capture"]
    sample = sample_path.read_bytes()
    source_path = HERE / fixture["input"]
    hevc = source_path.read_bytes()
    check(hashlib.sha256(hevc).hexdigest(), fixture["input_hevc_sha256"], "HEVC input")
    check(hashlib.sha256(sample).hexdigest(), fixture["expected_obu_sha256"], "15-picture AV1 capture")
    check(manifest["input_sha256"], fixture["input_hevc_sha256"], "manifest input")
    check(manifest["board_output_sha256"], fixture["expected_obu_sha256"], "manifest output")
    offset = 0
    for index, frame in enumerate(frames):
        end = offset + frame["input_bytes"]
        check(hashlib.sha256(hevc[offset:end]).hexdigest(), frame["input_sha256"], f"input AU {index}")
        offset = end
    check(offset, len(hevc), "input AU lengths")
    check(sum(frame["output_bytes"] for frame in frames), len(sample), "output frame lengths")
    for name, run in records["hardware"].items():
        if "completion_offsets_ns" in run:
            verify_paced(name, run, sample, len(hevc), fixture["unique_pictures"])
    if args.ffmpeg:
        verify_reconstruction(args.ffmpeg, source_path, "hevc", frames)
        for decoder in ("libdav1d", "libaom-av1"):
            verify_reconstruction(args.ffmpeg, sample_path, decoder, frames, fixture["av1_reconstruction_sha256"])
    if args.lab_work:
        verify_sources(records, args.lab_work)


if __name__ == "__main__":
    main()
