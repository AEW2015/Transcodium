#!/usr/bin/env python3
"""Audit live_cam3 --raw-sha256 events and native IVF without decoding again.

Exit zero means the recorded pairs pass the observed continuity and timing
checks. Consult strict_paired_acceptance for the separate hardware counter gate.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import struct
import sys

CAMERA = Path(__file__).resolve().parents[3]
sys.dont_write_bytecode = True
sys.path[:0] = [str(CAMERA / "ports/fixtures"), str(CAMERA / "verify")]
from check import FFMPEG, IVF_FRAME, IVF_HEADER, file_hash, require
from paired_acceptance import RAW_BYTES, q80, validate

HZ = 187_500_000
FOOTER = 64
HARDWARE = ("dma_drops", "raw_overflows")
DIGEST = re.compile(r"[0-9a-f]{64}")


def provenance(folder, result, require_j31):
    """Only label the input J31 when the bench retained the sensor startup."""
    bench = folder.parent
    resources = bench / "resources.json"
    if resources.is_file():
        data = json.loads(resources.read_text())
        result.update(profile=data["mode"], image_sha256=data["sha256"]["codec_shell.pdi"])
    sensor = bench / "sensor.log"
    if sensor.is_file():
        text = sensor.read_text()
        result["sensor_log_sha256"] = file_hash(sensor)
        if ("J31_ID=0x0477" in text and "J31_STREAM_ENABLED" in text
                and result.get("profile", "paired-fast") == "paired-fast"):
            result["source"] = "live J31"
            timing = re.search(r"J31_TIMING frame_lines=(\d+) line_clocks=(\d+)", text)
            if timing:
                result["j31_frame_lines"], result["j31_line_clocks"] = map(int, timing.groups())
    if require_j31:
        require(result["source"] == "live J31", "missing live J31 sensor startup evidence")


def counters_ok(summary, counters, n, result):
    require(summary.pop("type") == "summary", "expected final pair summary")
    missing = [key for key in HARDWARE if counters.get(key) is None]
    result.update(unavailable_counters=missing, all_drop_counters_available=not missing)
    for key in HARDWARE:
        counters.setdefault(key, None)
        summary.setdefault(key, None)
    require(summary == counters, "event summary and manifest counters differ")
    for key in ("capture_drops", "sensor_id_gaps", "pairing_drops", "decoded",
                "queue_high_water", "queue_capacity", "preview_drops", *HARDWARE):
        if key not in missing:
            require(type(summary[key]) is int and type(counters[key]) is int and counters[key] >= 0,
                    f"invalid counter {key}")
    require(counters["decoded"] == n, "capture-time decoder count mismatch")
    if counters["sensor_id_gaps"]:
        result["errors"].append("sensor ID gaps reported")
    # Only these two unavailable hardware metrics can be waived. A nonzero,
    # malformed or inconsistent value still fails the observed checks.
    waived = {f"missing or invalid {key}" for key in missing}
    strict = result["strict_paired_acceptance"]
    if any(error not in waived for error in strict["errors"]):
        result["errors"].append("strict paired acceptance has additional failures")


def check_frames(manifest, events, ivf, result):
    rows = manifest["frames"]
    n = len(rows)
    require(n >= 2 and n == manifest["av1_recorded_frames"], "full native recording required")
    first, last = rows[0], rows[-1]
    tick0, epoch = first["capture_timestamp"], first["epoch"]
    hashes = set()
    gaps = []
    previous = None
    raw_retained = manifest["reference_path"] is not None
    av1_bytes = 0
    with events.open(encoding="utf-8") as stream, ivf.open("rb") as native:
        header = IVF_HEADER.pack(b"DKIF", 0, 32, b"AV01", 1920, 1088, HZ, 1, n, 0)
        require(native.read(len(header)) == header, "bad IVF header, geometry, timebase or count")
        for i, row in enumerate(rows):
            result["checking_frame"] = i
            tick, fid, size = row["capture_timestamp"], row["frame_id"], row["av1_packet_bytes"]
            require(all(type(row[key]) is int and row[key] >= 0 for key in
                        ("capture_timestamp", "frame_id", "av1_packet_bytes", "epoch", "pts")),
                    "negative or invalid frame metadata")
            require(row["epoch"] == epoch and row["capture_timestamp_hz"] == HZ and
                    row["pts"] == tick-tick0, "epoch, timestamp or relative PTS mismatch")
            if previous is not None:
                require(tick > previous, "non-increasing sensor tick")
                gaps.append(tick-previous)
            previous = tick
            require(row["reference_offset"] == (i*RAW_BYTES if raw_retained else None),
                    "bad reference offset")
            require(row["av1_recorded"] is True and 0 < size <= 4*1024*1024-RAW_BYTES-FOOTER,
                    "missing or invalid packet size")
            event = json.loads(stream.readline())
            expected = dict(type="pair", epoch=epoch, sensor_frame_id=fid, raw_frame_id=fid,
                            av1_frame_id=fid, capture_timestamp_ns=tick*1_000_000_000//HZ,
                            width=1920, height=1080, coded_height=1088,
                            raw_complete=True, av1_complete=True, decoded=True,
                            raw_bytes=RAW_BYTES, av1_bytes=size)
            for key, value in expected.items():
                require(type(event[key]) is type(value) and event[key] == value,
                        f"bad pair event field {key}")
            require(DIGEST.fullmatch(event["raw_sha256"]), "invalid raw SHA-256")
            hashes.add(event["raw_sha256"])
            require(native.read(IVF_FRAME.size) == IVF_FRAME.pack(size, tick-tick0),
                    "IVF size or timestamp mismatch")
            require(len(native.read(size)) == size, "truncated AV1 payload")
            av1_bytes += size
        del result["checking_frame"]
        summary = json.loads(stream.readline())
        require(not stream.read(1) and not native.read(1), "trailing events or native stream data")
    strict = result["strict_paired_acceptance"]
    require(n == strict["pairs"] and n*RAW_BYTES == strict["raw_payload_bytes"] and
            av1_bytes == strict["av1_payload_bytes"], "aggregate event payload mismatch")
    elapsed = (last["capture_timestamp"]-tick0)/HZ
    fps = (n-1)/elapsed
    require(math.isclose(manifest["measured_capture_fps"], fps, rel_tol=1e-10),
            "manifest and sensor frame rates differ")
    host = manifest["elapsed_host_s"]
    require(math.isfinite(host) and host > 0, "bad host elapsed time")
    # The measured interval begins at the first capture. Count only the
    # following n-1 packet payloads, exactly as in paired_acceptance.validate.
    raw_rate = (n-1)*RAW_BYTES/elapsed
    av1_rate = (av1_bytes-first["av1_packet_bytes"])/elapsed
    result.update(frames=n, epoch=epoch, first_id=first["frame_id"], last_id=last["frame_id"],
                  capture_timestamp_hz=HZ, first_tick=tick0, last_tick=last["capture_timestamp"],
                  min_interval_ms=1000*min(gaps)/HZ, max_interval_ms=1000*max(gaps)/HZ,
                  elapsed_sensor_s=elapsed, sensor_fps=fps, elapsed_host_s=host,
                  host_fps_including_startup=n/host, decoded=summary["decoded"],
                  decode_basis="capture-time libdav1d pair events and decoder count",
                  raw_hashes_recorded=n, distinct_raw_hashes=len(hashes),
                  raw_hash_basis="capture-time padded I420 SHA-256, digest format checked only",
                  observed_dma_completions=n, completion_basis="one combined host result per recorded pair",
                  raw_payload_bytes=n*RAW_BYTES, av1_payload_bytes=av1_bytes,
                  peak_packet_bytes=max(row["av1_packet_bytes"] for row in rows),
                  raw_mb_s=raw_rate/1e6, av1_mbps=8*av1_rate/1e6,
                  combined_payload_mb_s=(raw_rate+av1_rate)/1e6,
                  combined_with_footer_mb_s=(raw_rate+av1_rate+FOOTER*fps)/1e6)
    counters_ok(summary, manifest["counters"], n, result)


def report(folder, mode, expected_frames=None, require_j31=False):
    folder = Path(folder).resolve()
    metadata, events = folder/"manifest.json", folder/"pairs.jsonl"
    result = dict(source="SCU200 paired capture", mode=mode, expected_frames=expected_frames,
                  errors=[])
    try:
        result["strict_paired_acceptance"] = validate(events, mode)
        manifest = json.loads(metadata.read_text())
        result["counters"] = manifest["counters"]
        require(manifest["schema_version"] == 2 and manifest["capture_clock"] == "sensor" and
                manifest["time_base"] == [1, HZ], "expected sensor-timed schema 2")
        require(manifest["av1_path"] == "camera-fpga-av1.ivf", "unexpected native path")
        ivf = folder/manifest["av1_path"]
        provenance(folder, result, require_j31)
        check_frames(manifest, events, ivf, result)
        if expected_frames is not None and expected_frames != result["frames"]:
            result["errors"].append(f"expected {expected_frames} frames")
        log = folder/"ffmpeg.log"
        if log.is_file() and log.stat().st_size:
            result["errors"].append("capture-time decoder logged errors")
        result["sha256"] = {p.name: file_hash(p) for p in (metadata, events, ivf)}
        # q80 streams FFmpeg trace_headers with -c:v copy. live_cam3 already
        # checked the size and order of every decoded picture during capture.
        result["q80_headers"] = q80(ivf)
        require(result["q80_headers"] == result["frames"], "Q80 header count mismatch")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, struct.error) as exc:
        result["errors"].append(str(exc))
    result["observed_pass"] = result["ok"] = not result["errors"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="live_cam3 output directory")
    parser.add_argument("--mode", required=True, choices=("minute", "long"))
    parser.add_argument("--expected-frames", type=int, help="also check the exact requested count")
    parser.add_argument("--require-j31", action="store_true", help="require IMX477 ID and streaming in sensor.log")
    args = parser.parse_args()
    os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ["PATH"]
    result = report(args.folder, args.mode, args.expected_frames, args.require_j31)
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["ok"] else 1)
