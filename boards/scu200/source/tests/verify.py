"""Compare captured device hashes with codec references, offline."""
import csv
import json
import math
from pathlib import Path
import subprocess
import tempfile

from fixtures import FFMPEG, plane_hashes


def require_equal(actual, expected, label):
    for i, (left, right) in enumerate(zip(actual, expected)):
        if left != right:
            raise ValueError(f"{label} mismatch at frame {i}: {left!r} != {right!r}")
    if len(actual) != len(expected):
        raise ValueError(f"{label} length mismatch: {len(actual)} vs {len(expected)}")


def decoded_hashes(path, codec, width, height):
    fmt = ["-f", "obu"] if path.suffix == ".obu" else []
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error"] + fmt + ["-select_streams", "v:0", "-show_entries",
        "stream=codec_name,width,height,pix_fmt", "-of", "json", str(path)]))
    if len(info["streams"]) != 1 or (info["streams"][0]["codec_name"],
            info["streams"][0]["width"], info["streams"][0]["height"],
            info["streams"][0]["pix_fmt"]) != ("av1", width, height, "yuv420p"):
        raise ValueError("capture format differs from the declared 8-bit 4:2:0 AV1 picture")
    cmd = FFMPEG + ["-v", "error"] + fmt + [
        "-c:v", codec, "-i", str(path), "-map", "0:v:0", "-pix_fmt", "nv12",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    size = width * height * 3 // 2
    hashes = []
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as decoder:
        while data := decoder.stdout.read(size):
            if len(data) != size:
                raise ValueError(f"{codec} returned a partial frame")
            hashes.append(plane_hashes(data, width, height))
        if decoder.wait() or not hashes:
            raise ValueError(f"{codec} failed to decode a complete frame")
    return hashes


def capture_metrics(path, frames, output_size=None, source_units=None, output_packets=None, pace_fps=30):
    with path.open(newline="") as f:
        records = list(csv.DictReader(f))
    require_equal([int(row["pts"]) for row in records], [row["pts"] for row in frames], "timing PTS")
    if len(records) < 2:
        raise ValueError("timing requires at least two frames")
    if source_units is not None:
        required = {"source_index", "input_bytes", "tag", "result_tag", "result_pts",
                    "status", "error_code", "job_cycles", "deadline_ns"}
        if not required <= records[0].keys():
            raise ValueError("capture CSV is missing native completion fields")
        source_indices = [i % len(source_units) for i in range(len(records))]
        require_equal([int(row["source_index"]) for row in records], source_indices, "source index")
        require_equal([int(row["input_bytes"]) for row in records],
                      [source_units[i]["size"] for i in source_indices], "input bytes")
    start = [int(row["submit_ns"]) for row in records]
    end = [int(row["complete_ns"]) for row in records]
    if any(a >= b for values in (start, end) for a, b in zip(values, values[1:])):
        raise ValueError("submission and completion timestamps must be increasing")
    if any(a > b for a, b in zip(start, end)):
        raise ValueError("completion precedes submission")
    sizes = [int(row["output_bytes"]) for row in records]
    if min(sizes) <= 0:
        raise ValueError("each picture requires a non-empty completion")
    if output_size is not None and sum(sizes) != output_size:
        raise ValueError("completion byte counts differ from the bitstream capture size")
    if output_packets is not None:
        expected_sizes, expected_keys = zip(*output_packets)
        require_equal(sizes, list(expected_sizes), "output packet lengths")
        require_equal([bool(int(row["flags"]) & 1) for row in records], list(expected_keys), "output keyframe flags")
    if all(key in records[0] for key in ("tag", "result_tag", "result_pts", "status", "error_code")):
        require_equal([int(row["tag"]) for row in records], list(range(len(records))), "submit tag")
        require_equal([int(row["result_tag"]) for row in records], list(range(len(records))), "result tag")
        require_equal([int(row["result_pts"]) for row in records], [row["pts"] for row in frames], "result PTS")
        if any(int(row["status"]) & 7 != 2 or int(row["error_code"]) for row in records):
            raise ValueError("capture contains an unfinished or failed codec completion")
    latency = sorted((b - a) / 1e6 for a, b in zip(start, end))
    retired = max_pending = 0
    for i, when in enumerate(start):
        while end[retired] < when:
            retired += 1
        max_pending = max(max_pending, i + 1 - retired)
    elapsed = (end[-1] - end[0]) / 1e9
    result = {"output_fps": (len(end) - 1) / elapsed, "completion_span_s": elapsed,
              "bytes": sum(sizes), "max_inflight": max_pending,
              "latency_ms": {str(p): latency[math.ceil(len(latency)*p/100)-1] for p in (50, 95, 99)},
              "first_completion_latency_ms": (end[0] - start[0]) / 1e6,
              "drain_after_last_submit_ms": (end[-1] - start[-1]) / 1e6,
              "worst_completion_gap_ms": max(b - a for a, b in zip(end, end[1:])) / 1e6}
    if "job_cycles" in records[0]:
        cycles = [int(row["job_cycles"]) for row in records]
        if min(cycles) <= 0:
            raise ValueError("every successful job requires a positive hardware cycle count")
        result["worst_job_cycles"] = max(cycles)
        cycles.sort()
        result["job_cycles"] = {str(p): cycles[math.ceil(len(cycles)*p/100)-1] for p in (50, 95, 99)}
    if "deadline_ns" in records[0]:
        deadlines = [int(row["deadline_ns"]) for row in records]
        if any(deadlines):
            if not isinstance(pace_fps, int) or not 1 <= pace_fps <= 1_000_000_000:
                raise ValueError("invalid capture pace_fps")
            expected = [deadlines[0] + i * 1_000_000_000 // pace_fps for i in range(len(records) + 1)]
            require_equal(deadlines, expected[:-1], f"{pace_fps} FPS submit deadlines")
            if any(a < b for a, b in zip(start, deadlines)):
                raise ValueError("a job was submitted before its deadline")
            result["max_submit_lateness_ms"] = max(a-b for a, b in zip(start, deadlines)) / 1e6
            result["missed_next_frame_deadlines"] = sum(
                finished > next_deadline for finished, next_deadline in zip(end, expected[1:]))
            result["final_completion_lateness_ms"] = (end[-1] - deadlines[-1]) / 1e6
            # Drop one complete source playlist from the steady-state measurement.
            warmup = len(source_units) if source_units is not None else 0
            if warmup and len(end) - warmup >= 2:
                steady_end = end[warmup:]
                phases = [completion - deadline for completion, deadline in zip(steady_end, deadlines[warmup:])]
                result["warmup_pictures"] = warmup
                result["steady_output_fps"] = (len(steady_end) - 1) * 1e9 / (steady_end[-1] - steady_end[0])
                result["steady_backlog_growth_ms"] = (phases[-1] - phases[0]) / 1e6
                result["steady_phase_span_ms"] = (max(phases) - min(phases)) / 1e6
    return result
