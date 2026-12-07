#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Replay and pace HEVC or ProRes fixtures on the Avant-E natural-color images."""

import argparse
import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import time

from demo import FOOTER, sha256, transact, wait_for_ddr

RESPONSE_BYTES = 16384
MAX_INPUT_BYTES = 196608


def packets(fixture, codec="hevc", *, input_limit=MAX_INPUT_BYTES,
            output_limit=RESPONSE_BYTES - FOOTER.size):
    manifest = json.loads((fixture / "manifest.json").read_text())
    source = (fixture / f"input.{codec}").read_bytes()
    av1_path = fixture / "expected.obu"
    av1 = av1_path.read_bytes()
    if sha256(source) != manifest["input_sha256"]:
        raise ValueError("Input fixture digest mismatch")
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-f", "obu", "-show_packets",
        "-show_entries", "packet=size", "-of", "json", av1_path
    ], text=True)
    access_units = manifest["access_units"]
    av1_packets = json.loads(probe)["packets"]
    if not access_units or len(access_units) != len(av1_packets):
        raise ValueError("Input and AV1 oracles have different picture counts")
    result = []
    input_at = av1_at = 0
    for unit, encoded in zip(access_units, av1_packets):
        length = unit["size"]
        if unit["offset"] != input_at or not 1 <= length <= input_limit:
            raise ValueError("Invalid fixture access-unit layout")
        av1_length = int(encoded["size"])
        if not 1 <= av1_length <= output_limit:
            raise ValueError("AV1 fixture access unit exceeds the board response capacity")
        end = av1_at + av1_length
        result.append((source[input_at:input_at + length], av1[av1_at:end]))
        av1_at = end
        input_at += length
    if (input_at, av1_at) != (len(source), len(av1)):
        raise ValueError("Fixture access-unit lengths do not cover input and output")
    return result


def request(command, payload):
    padded = payload + b"\0" * (-len(payload) % 4)
    return struct.pack("<4sI", command, len(payload)) + padded


def report_profile(reply, *, prores):
    marker, captured, replay, surface, writes, reads = struct.unpack_from("<4s5I", reply, len(reply) - 36)
    if marker != b"PRF1":
        return
    fields = {"captured_bytes": captured & 0x3ffff, "axi_write_responses": writes, "axi_read_beats": reads}
    if prores:
        fields.update(capture_crc=captured >> 18, decoder_status=replay & 15,
                      decoder_flags=(replay >> 4) & 15, width=(replay >> 20) & 0xfff,
                      height=(replay >> 8) & 0xfff, decoded_words=surface & 0x3fffff,
                      decoded_crc=surface >> 22)
    else:
        fields.update(replayed_bytes=replay & 0x3ffff, capture_crc=captured >> 18, replay_crc=surface >> 22,
                      decoder_flags=replay >> 18, surface_words=surface & 0x3fffff)
    print(json.dumps(fields), flush=True)


def response(reply, status=0, *, prores=False):
    magic, actual_status, length = FOOTER.unpack_from(reply, len(reply) - FOOTER.size)
    if magic != b"TCV1" or actual_status != status or length > len(reply) - FOOTER.size:
        if length <= len(reply) - 36:
            report_profile(reply, prores=prores)
        raise RuntimeError(f"Bad response {magic!r}, status {actual_status:#04x}, length {length}")
    return reply[:length]


def verify(actual, expected):
    if actual != expected:
        raise ValueError(f"AV1 output differs from the SCU200 oracle ({len(actual)} vs {len(expected)} bytes, "
                         f"received SHA-256 {sha256(actual)})")


def frame_hashes(decoder, path):
    output = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", decoder,
        "-f", "obu", "-i", path, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
        "-f", "framehash", "-hash", "sha256", "pipe:1",
    ], text=True)
    return [line.rsplit(",", 1)[-1].strip() for line in output.splitlines() if line and not line.startswith("#")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--count", type=int)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--measure-transport", action="store_true")
    parser.add_argument("--observe-host", action="store_true",
                        help="include host-readable output and capture write timestamps in the CSV")
    parser.add_argument("--codec", choices=("hevc", "prores"), default="hevc")
    parser.add_argument("--serial", default="000000000001")
    args = parser.parse_args()
    prores = args.codec == "prores"
    if prores and args.measure_transport:
        parser.error("the orphan-continuation transport control requires HEVC")
    frames = packets(args.fixture, args.codec)
    count = len(frames) if args.count is None else args.count
    if count < 1 or args.fps < 1:
        parser.error("picture count and cadence must be positive")
    fixture_hashes = frame_hashes("libdav1d", args.fixture / "expected.obu")
    if len(fixture_hashes) != len(frames):
        raise ValueError("AV1 decoder returned an unexpected fixture frame count")

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    interval = 1_000_000_000 / args.fps
    missed = 0
    completed = []
    round_trips = []
    with args.capture.open("xb") as capture, args.csv_path.open("x", newline="") as csv_output:
        rows = csv.writer(csv_output)
        columns = ("sequence", "fixture", "input_bytes", "output_bytes", "release_ns", "submit_ns",
                   "complete_ns", "deadline_ns", "deadline_met", "usb_write_ns", "usb_read_ns")
        if args.observe_host:
            columns += ("host_readable_ns", "capture_return_ns", "capture_write_ns")
        rows.writerow(columns)
        session.open()
        try:
            wait_for_ddr(backend, session.device)
            # Confirm the reply size before sending a large access unit.
            verify(response(transact(backend, session.device, request(b"PROR" if prores else b"GOP0", b""),
                                     RESPONSE_BYTES), status=0xe0, prores=prores), b"")
            if args.measure_transport:
                idr, expected = frames[0]
                verify(response(transact(backend, session.device, request(b"HEVC", idr), RESPONSE_BYTES)), expected)
                for payload, _ in frames:
                    times = []
                    reply = transact(backend, session.device, request(b"GOP+", payload), RESPONSE_BYTES,
                                     phase_times=times)
                    verify(response(reply, status=0xe6), b"")
                    print(json.dumps({"transport_control_bytes": len(payload), "write_ns": times[0], "read_ns": times[1]}))
            origin = time.monotonic_ns()
            for sequence in range(count):
                index = sequence % len(frames)
                payload, expected = frames[index]
                command = b"PROR" if prores else (b"GOP0" if index == 0 else b"GOP+")
                upload = request(command, payload)
                release = round(sequence * interval)
                deadline = round((sequence + 1) * interval)
                remaining = origin + release - time.monotonic_ns()
                if remaining > 0:
                    time.sleep(remaining / 1e9)
                start = time.monotonic_ns() - origin
                times = []
                reply = transact(backend, session.device, upload, RESPONSE_BYTES, phase_times=times)
                finish = time.monotonic_ns() - origin
                output = response(reply, prores=prores)
                if args.observe_host:
                    host_readable = time.monotonic_ns() - origin
                capture.write(output)
                if args.observe_host:
                    capture_return = time.monotonic_ns() - origin
                if output != expected:
                    report_profile(reply, prores=prores)
                    verify(output, expected)
                missed += finish > deadline
                completed.append(finish)
                round_trips.append((finish - start) / 1e6)
                row = (sequence, index, len(payload), len(output), release, start, finish, deadline,
                       finish <= deadline, *times)
                if args.observe_host:
                    row += (host_readable, capture_return, capture_return - host_readable)
                rows.writerow(row)
        finally:
            session.close()
    expected_hashes = [fixture_hashes[i % len(frames)] for i in range(count)]
    for decoder in ("libdav1d", "libaom-av1"):
        if frame_hashes(decoder, args.capture) != expected_hashes:
            raise ValueError(f"{decoder} decoded frames differ from the SCU200 oracle")
    round_trips.sort()
    print(json.dumps({
        "pictures": count, "matched_av1_bytes": args.capture.stat().st_size, "missed_deadlines": missed,
        "fps": (count - 1) * 1e9 / (completed[-1] - completed[0]) if count > 1 else None,
        "p50_roundtrip_ms": round_trips[math.ceil(.5 * count) - 1],
        "p99_roundtrip_ms": round_trips[math.ceil(.99 * count) - 1],
        "max_roundtrip_ms": round_trips[-1], "verified_decoders": ["libdav1d", "libaom-av1"],
    }))


if __name__ == "__main__":
    main()
