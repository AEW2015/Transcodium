#!/usr/bin/env python3
"""Replay camera-derived AVC I_PCM input through the archived P5 native RTL model."""

from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from score_output_quality import measure, sha256


HERE = Path(__file__).resolve().parent
MODEL_RECEIPT = HERE.parents[2] / "benchmarks/hawkeye/avc-av1-1080-native-p-skip-rtl.json"
ORACLE_SHA256 = "cbda70ed78fd569887f25433f034dac7610b9ad3a247891f627e41b0ed3e4f09"
PICTURES, FPS = 12, 32
PERIOD_NS = 1_000_000_000 // FPS
FRAME_BYTES = 1920 * 1080 * 3 // 2
SCALER = "scale=1920:1080:flags=lanczos+accurate_rnd+bitexact:in_range=tv:out_range=tv"
EVENT = re.compile(r"^AVC_V5_PACED sequence=(\d+) release_ns=(\d+) upload_start_ns=(\d+) uploaded_ns=(\d+) "
                   r"submitted_ns=(\d+) fenced_ns=(\d+) complete_ns=(\d+)$", re.M)
EVENT_KEYS = ("sequence", "release_ns", "upload_start_ns", "uploaded_ns", "submitted_ns", "fenced_ns", "complete_ns")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def run(command, log, timeout=300):
    with log.open("wb") as evidence:
        subprocess.run(command, stdout=evidence, stderr=subprocess.STDOUT, check=True, timeout=timeout)


def prepare_fixture(output, normalized, pcm, oracle, expected, frame_step):
    fixture = output / "fixture"
    fixture.mkdir()
    avc = json.loads((pcm / "result.json").read_text())
    check(sha256(normalized) == avc["independent_decoded_sha256"] == avc["fixture_sha256"],
          "stock H.264 reconstruction differs from the normalized camera pictures")
    sizes = [tuple(map(int, line.split())) for line in expected.read_text().splitlines()]
    check([frame["sequence"] for frame in avc["frames"]] == [row[0] for row in sizes] == list(range(PICTURES)),
          "encoder picture count or output order differs")
    schedule = [f"{PICTURES} {PICTURES}"]
    pictures = []
    with (pcm / "capture.h264").open("rb") as encoded, oracle.open("rb") as reference:
        for i, (encoded_frame, oracle_frame) in enumerate(zip(avc["frames"], sizes, strict=True)):
            input_bytes, output_bytes, keyframe = encoded_frame["bytes"], oracle_frame[1], int(i % 3 == 0)
            check(0 < input_bytes <= 3_150_000 and 0 < output_bytes <= 8192, f"picture {i} exceeds the P5 fixture buffers")
            incoming, outgoing = fixture / f"input-{i}.h264", fixture / f"expected-{i}.obu"
            incoming.write_bytes(encoded.read(input_bytes))
            outgoing.write_bytes(reference.read(output_bytes))
            check(incoming.stat().st_size == input_bytes and outgoing.stat().st_size == output_bytes,
                  f"picture {i} has truncated encoded data")
            schedule.append(f"{input_bytes} {output_bytes} 1 {keyframe}")
            pictures.append({"sequence": i, "source_display_frame": i * frame_step, "input_bytes": input_bytes,
                             "input_sha256": sha256(incoming), "output_bytes": output_bytes,
                             "output_sha256": sha256(outgoing), "output_keyframe": bool(keyframe)})
        check(not encoded.read(1) and not reference.read(1), "unaccounted encoded data")
    (fixture / "schedule.txt").write_text("\n".join(schedule) + "\n")
    return fixture, pictures, avc["elementary_sha256"]


def score_events(trace):
    check(f"AVC_V5_PACED_PASS frames={PICTURES} " in trace and "P5_PROFILE_SKIP_TOTAL 0" in trace and
          "AVC_V5_H2C_QUARANTINE" in trace, "native transport or recovery checks are missing")
    events = [dict(zip(EVENT_KEYS, map(int, row), strict=True)) for row in EVENT.findall(trace)]
    check([event["sequence"] for event in events] == list(range(PICTURES)), "model event count or order differs")
    releases, completions = ([event[key] for event in events] for key in ("release_ns", "complete_ns"))
    check(releases == [releases[0] + i * PERIOD_NS for i in range(PICTURES)] and
          all(a < b for a, b in zip(completions, completions[1:])), "native release grid or completion order differs")
    delays = [finish - release for release, finish in zip(releases, completions, strict=True)]
    return {"events": events, "release_hz": FPS,
            "first_to_last_retirement_interval_fps": (PICTURES - 1) * 1e9 / (completions[-1] - completions[0]),
            "worst_release_to_retire_ms": max(delays) / 1e6,
            "missed_50ms_deadlines": sum(delay > 50_000_000 for delay in delays),
            "peak_due_unretired": max(sum(start <= release < finish for start, finish in zip(releases, completions, strict=True))
                                      for release in releases)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="local camera video")
    parser.add_argument("output", type=Path, help="new private output directory")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--native-model", type=Path, required=True, help="archived P5 native Verilator executable")
    parser.add_argument("--av1-oracle", type=Path, required=True, help="archived standalone AV1 oracle executable")
    parser.add_argument("--frame-step", type=int, default=36, help="step in displayed source frames")
    args = parser.parse_args()
    try:
        ffmpeg, verilator = shutil.which(args.ffmpeg), shutil.which(args.verilator)
        check(ffmpeg and verilator and args.frame_step > 0, "FFmpeg, Verilator and a positive frame step are required")
        input_video, output = args.input.resolve(strict=True), args.output.resolve()
        model, standalone = args.native_model.resolve(strict=True), args.av1_oracle.resolve(strict=True)
        published = json.loads(MODEL_RECEIPT.read_text())
        check(sha256(model) == published["native_model_sha256"] and sha256(standalone) == ORACLE_SHA256,
              "model or standalone oracle differs from the archived P5 replay")
        output.mkdir(mode=0o700, parents=True)
        normalized = output / "normalized.i420"
        selection = f"select=not(mod(n\\,{args.frame_step})),{SCALER}"
        run([ffmpeg, "-nostdin", "-v", "warning", "-xerror", "-threads", "2", "-filter_threads", "1", "-i", input_video,
             "-map", "0:v:0", "-vf", selection, "-frames:v", str(PICTURES), "-fps_mode", "passthrough",
             "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", normalized],
            output / "normalize.log")
        check(normalized.stat().st_size == PICTURES * FRAME_BYTES, "input lacks twelve selected complete pictures")
        with normalized.open("rb") as pictures:
            sample_hashes = [hashlib.sha256(pictures.read(FRAME_BYTES)).hexdigest() for _ in range(PICTURES)]
        check(len(set(sample_hashes)) == PICTURES, "selected camera pictures are not all distinct")
        oracle, reconstruction, oracle_log = (output / name for name in ("oracle.obu", "oracle.i420", "oracle.tsv"))
        run([standalone, normalized, oracle, reconstruction], oracle_log)
        with TemporaryDirectory(prefix="pcm-", dir=output) as scratch:
            pcm = Path(scratch) / "encoder"
            run([sys.executable, "-B", HERE.parent / "transcoder/codec/replay_avc_pcm.py", pcm, normalized, "--no-directed",
                 "--verilator", verilator, "--ffmpeg", ffmpeg], output / "pcm.log")
            fixture, rows, input_sha = prepare_fixture(output, normalized, pcm, oracle, oracle_log, args.frame_step)
        capture, trace = output / "capture.obu", output / "native.log"
        run([model, f"+fixture={fixture}", f"+capture={capture}", "+timeout-ns=900000000"], trace, timeout=900)
        capture_sha = sha256(capture)
        check(capture_sha == sha256(oracle), "native model bitstream differs from the standalone AV1 oracle")
        timing = score_events(trace.read_text())
        reconstructions = {}
        golden_sha = sha256(reconstruction)
        for codec in ("libdav1d", "libaom-av1"):
            raw = output / f"{codec}.i420"
            run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-f", "obu", "-c:v", codec, "-i", capture,
                 "-map", "0:v:0", "-pix_fmt", "yuv420p", "-c:v", "rawvideo", "-threads:v", "1", "-f", "rawvideo", raw],
                output / f"{codec}.log")
            reconstructions[codec] = sha256(raw)
            check(reconstructions[codec] == golden_sha, f"{codec} reconstruction differs from the standalone oracle")
        quality = measure(ffmpeg, "1080p", FPS, output / "libdav1d.i420", normalized, capture.stat().st_size)
        receipt = {"scope": "P5 board-top RTL with modeled PCIe and DDR, camera-derived AVC I_PCM to restricted AV1",
                   "physical_measurement": False, "base_id": published["base_id"], "native_model_sha256": sha256(model),
                   "standalone_av1_sha256": sha256(standalone), "local_source_sha256": sha256(input_video),
                   "normalized_sample_sha256": sample_hashes, "norm_scaler": SCALER, "staged_avc_sha256": input_sha,
                   "stock_avc_matches_normalized": True, "frames": rows, "capture_sha256": capture_sha,
                   "native_trace_sha256": sha256(trace), "stock_av1_reconstruction_sha256": reconstructions,
                   "timing": timing, "quality": quality}
        (output / "result.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")
        print(output / "result.json")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"camera replay failed: {error}\n")


if __name__ == "__main__":
    main()
