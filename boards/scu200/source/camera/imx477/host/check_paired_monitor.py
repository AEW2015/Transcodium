#!/usr/bin/env python3
"""Compare a saved live monitor CSV against one continuous full-resolution decode and VMAF pass."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory

from score_fpga_av1 import IVF_FRAME, IVF_HEADER, MODEL, file_hash, find_vmaf

ROOT = Path(__file__).resolve().parents[1]
RAW = 1920*1088*3//2
VISIBLE = 1920*1080*3//2
TOLERANCE = 1e-6


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ffmpeg():
    for path in (os.getenv("SCU200_CAMERA_FFMPEG"), Path(sys.executable).with_name("ffmpeg"),
                 shutil.which("ffmpeg")):
        if path and os.access(path, os.X_OK):
            return str(path)
    raise FileNotFoundError("Set SCU200_CAMERA_FFMPEG to a local FFmpeg with libdav1d")


def inspect_capture(folder, manifest, ivf, reference):
    frames = manifest["frames"]
    count = len(frames)
    require(manifest["schema_version"] == 2 and manifest["capture_clock"] == "sensor" and
            count >= 2 and manifest.get("reference_path") and manifest["av1_recorded_frames"] == count,
            "Need a complete sensor capture with raw I420, native AV1 and at least two pictures")
    counters = manifest["counters"]
    require(counters["decoded"] == count and
            all(counters[k] == 0 for k in ("capture_drops", "pairing_drops", "sensor_id_gaps")),
            "Missing or dropped pairs")
    first_id, epoch = frames[0]["frame_id"], frames[0]["epoch"]
    first_tick, hz = frames[0]["capture_timestamp"], frames[0]["capture_timestamp_hz"]
    require(hz > 0 and manifest["time_base"] == [1,hz], "Invalid sensor timebase")
    source = folder/manifest["reference_path"]
    require(source.stat().st_size == count*RAW, "Incorrect raw file size")
    raw_hash = hashlib.sha256()
    scores, packet_sizes = [], []
    previous = first_tick-1
    with (source.open("rb") as raw, ivf.open("rb") as packets, reference.open("wb") as visible,
          (folder/"pairs.jsonl").open() as events, (folder/"live.csv").open(newline="") as recorded):
        header = IVF_HEADER.pack(b"DKIF",0,32,b"AV01",1920,1088,hz,1,count,0)
        require(packets.read(len(header)) == header, "IVF geometry, timebase or frame count mismatch")
        rows = csv.DictReader(recorded)
        for i, frame in enumerate(frames):
            row = next(rows, None)
            require(row is not None, f"Missing live score at {i}")
            tick, sensor = frame["capture_timestamp"], first_id+i
            size = frame["av1_packet_bytes"]
            require(frame["frame_id"] == sensor and frame["epoch"] == epoch and tick > previous and
                    frame["capture_timestamp_hz"] == hz and frame["pts"] == tick-first_tick and
                    frame["reference_offset"] == i*RAW and frame["av1_recorded"] and size > 0,
                    f"Manifest ID, time, offset or size mismatch at {i}")
            previous = tick
            require(packets.read(IVF_FRAME.size) == IVF_FRAME.pack(size,tick-first_tick) and
                    len(packets.read(size)) == size, f"Incorrect native packet at {i}")
            packet_sizes.append(size)
            for key, value in dict(index=i, sensor_id=sensor, tick=tick, tick_hz=hz,
                                   raw_bytes=RAW, av1_bytes=size).items():
                require(int(row[key]) == value, f"CSV {key} mismatch at {i}")
            score = float(row["vmaf"])
            require(math.isfinite(score) and 0 <= score <= 100, f"Invalid live VMAF at {i}")
            scores.append(score)
            padded = raw.read(RAW)
            raw_hash.update(padded)
            event = json.loads(events.readline())
            for key, value in dict(type="pair", raw_frame_id=sensor, sensor_frame_id=sensor,
                                   av1_frame_id=sensor, epoch=epoch, raw_bytes=RAW, av1_bytes=size,
                                   capture_timestamp_ns=tick*1_000_000_000//hz, raw_complete=True,
                                   av1_complete=True, decoded=True, width=1920, height=1080,
                                   coded_height=1088, raw_sha256=hashlib.sha256(padded).hexdigest()).items():
                require(event.get(key) == value, f"Pair event {key} mismatch at {i}")
            pixels = memoryview(padded)
            offset = 0
            for div in (1,4,4):
                end = offset + 1920*1080//div
                visible.write(pixels[offset:end])
                offset += 1920*1088//div
                require(pixels[end:offset] == b"\x80"*(offset-end), f"Non-neutral padding at {i}")
        require(next(rows, None) is None and not packets.read(1), "Extra live rows or IVF packets")
        require(json.loads(events.readline()) == dict(type="summary", **counters) and
                not events.read().strip(), "Pair summary mismatch")
    elapsed = (previous-first_tick)/hz
    fps = (count-1)/elapsed
    require(math.isclose(fps, manifest["measured_capture_fps"], rel_tol=1e-8), "Incorrect sensor fps")
    # The first arrival is the start of the measured interval. Report a
    # separate complete-stream rate including the first coded key picture.
    summary = dict(frames=count, first_sensor_id=first_id, last_sensor_id=first_id+count-1,
                   raw_sha256_matched=count, reference_sha256=raw_hash.hexdigest(),
                   ivf_sha256=file_hash(ivf), live_csv_sha256=file_hash(folder/"live.csv"),
                   sensor_fps=fps, preview_drops=counters["preview_drops"], av1_bytes=sum(packet_sizes),
                   raw_mbps_measured=8*RAW*fps/1e6,
                   av1_mbps_measured=8*sum(packet_sizes[1:])/elapsed/1e6,
                   av1_mbps_at_sensor_fps=8*sum(packet_sizes)*fps/count/1e6)
    saved = folder/"live.json"
    summary["live_summary_checked"] = saved.is_file()
    if saved.is_file():
        monitor = json.loads(saved.read_text())
        require(monitor["model"] == MODEL, "Monitor used a different VMAF model")
        for key, value in dict(frames=count, start_id=first_id, frame_id=first_id+count-1,
                               gaps=0, av1_mbps=summary["av1_mbps_measured"],
                               raw_mbps=summary["raw_mbps_measured"], fps=fps,
                               mean_vmaf=statistics.fmean(scores), frame_vmaf=scores[-1]).items():
            require(math.isclose(monitor[key], value, rel_tol=1e-10, abs_tol=1e-8),
                    f"Incorrect live.json {key}")
    return scores, summary


def check(folder):
    manifest = json.loads((folder/"manifest.json").read_text())
    ivf = folder/manifest["av1_path"]
    build = ROOT/"build"
    build.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=build, prefix="monitor-check.") as work:
        work = Path(work)
        ref, decoded, report = work/"reference.yuv", work/"decoded.yuv", work/"scores.json"
        live, result = inspect_capture(folder, manifest, ivf, ref)
        subprocess.run([ffmpeg(), "-nostdin", "-v", "error", "-xerror", "-f", "ivf",
                        "-threads", "4", "-c:v", "libdav1d", "-i", ivf, "-map", "0:v:0",
                        "-vf", "crop=1920:1080:0:0:exact=1", "-fps_mode", "passthrough",
                        "-pix_fmt", "yuv420p", "-f", "rawvideo", decoded], check=True)
        require(ref.stat().st_size == decoded.stat().st_size == len(live)*VISIBLE,
                "Visible I420 or decoded frame count mismatch")
        subprocess.run([find_vmaf(), "-q", "-r", ref, "-d", decoded, "-w", "1920", "-h", "1080",
                        "-p", "420", "-b", "8", "--threads", "4", "--json", "--model",
                        f"version={MODEL}", "-o", report], check=True)
        output = json.loads(report.read_text())
    require(len(output["frames"]) == len(live), "Incomplete continuous VMAF result")
    offline = []
    for i, frame in enumerate(output["frames"]):
        value = float(frame["metrics"]["vmaf"])
        require(frame["frameNum"] == i and 0 <= value <= 100, f"Invalid offline VMAF at {i}")
        offline.append(value)
    errors = [abs(a-b) for a,b in zip(live, offline)]
    failed = [i for i,e in enumerate(errors) if e > TOLERANCE]
    result.update(model=MODEL, vmaf_version=output["version"], live_vmaf_mean=statistics.fmean(live),
                  continuous_vmaf_mean=statistics.fmean(offline), max_abs_error=max(errors),
                  tolerance=TOLERANCE, matched_scores=len(live)-len(failed), passed=not failed)
    if failed:
        i = failed[0]
        result["first_mismatch"] = dict(index=i, live=live[i], continuous=offline[i])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="saved --save-raw --raw-sha256 recording with live.csv")
    try:
        result = check(parser.parse_args().capture.resolve())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        result = dict(passed=False, error=str(exc))
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["passed"] else 1)
