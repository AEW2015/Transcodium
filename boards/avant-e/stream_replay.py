#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Replay chunked AVC, HEVC and AV1 access units over the Avant-E FT601."""

import argparse
import ctypes
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from statistics import median
import struct
import subprocess
import time

from demo import sha256, transact
from natural import frame_hashes, packets

CHUNK = 8192
REPLY = 16384
SHORT_REPLY = 1024
FOOTER = struct.Struct("<4sIII")
PROFILE_REPLY = struct.Struct("<4s9I")
PROFILE_COUNTERS = (
    "elapsed", "entropy_lane0_active", "entropy_lane1_active", "entropy_lane2_active",
    "parser_waiting_input", "reconstruction_active", "reconstruction_waiting_entropy",
    "reconstructed_sample_stalled", "encoded_output_stalled",
)
END, PENDING, CODEC_ERROR, ONLINE, PROTOCOL_ERROR = (1 << bit for bit in range(5))
LAST, RESET, TRACE, PROFILE, SHORT = (1 << bit for bit in range(16, 21))
MAX_PICTURE = 5 * 1024 * 1024
PRORES_CHUNK = 32768
AV11_COMPACT_MAX_CHUNK = 262140
AV11_WORD_COUNT = 1 << 21
AV11_NO_REPLY = 1 << 22
ROUTES = {"avc_hevc": b"HVC1", "prores_avc": b"AVC1", "prores_avc_fast": b"AVR1",
          "prores_av1_stream": b"AV11"}
AV1_DECODERS = ("libdav1d", "libaom-av1")
NS_PER_SECOND = 1_000_000_000
NS_PER_MS = 1_000_000


class CodecRejected(ValueError):
    pass


@dataclass
class TransferTiming:
    phases: list[int] = field(default_factory=list)
    request_bytes: int = 0
    reply_bytes: int = 0
    last_reply_ns: int = 0
    unpack_ns: int = 0


def timing_summary(records):
    groups = {}
    for key in ("submit_delay_ns", "round_trip_ns", "release_to_output_ns",
                "ft601_write_ns", "ft601_read_wait_ns", "unpack_ns", "capture_write_ns"):
        values = sorted(row[key] for row in records if row[key] is not None)
        if values:
            groups[key.removesuffix("_ns")] = {
                "p50": round(median(values) / NS_PER_MS, 3),
                "p99": round(values[math.ceil(len(values) * 0.99) - 1] / NS_PER_MS, 3),
                "max": round(values[-1] / NS_PER_MS, 3),
            }
    return groups


def unpack_runs(data):
    result = bytearray()
    at = 0
    while at < len(data):
        marker = data.find(b"\xff", at)
        if marker < 0:
            result.extend(data[at:])
            break
        result.extend(data[at:marker])
        if marker + 2 >= len(data) or data[marker + 1] == 0:
            raise ValueError("Truncated or empty packed run")
        result.extend(bytes([data[marker + 2]]) * data[marker + 1])
        at = marker + 3
        if len(result) > MAX_PICTURE:
            raise ValueError("Unpacked picture exceeded the output limit")
    if len(result) > MAX_PICTURE:
        raise ValueError("Unpacked picture exceeded the output limit")
    return bytes(result)


def native_unpacker(path):
    unpack = ctypes.CDLL(str(path.resolve(strict=True))).stream_unpack
    unpack.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
    unpack.restype = ctypes.c_size_t
    scratch = ctypes.create_string_buffer(MAX_PICTURE)

    def run(data):
        size = unpack(bytes(data), len(data), scratch, MAX_PICTURE)
        if not size:
            raise ValueError("Native unpacker rejected the stream")
        return ctypes.string_at(scratch, size)

    return run


def stream_request(payload, qualifiers):
    if len(payload) > 0xffff:
        if len(payload) % 4:
            raise ValueError("AV11 word-count request is unaligned")
        descriptor = len(payload) // 4 | AV11_WORD_COUNT
    else:
        descriptor = len(payload)
    return struct.pack("<4sI", b"XFR1", descriptor | qualifiers) + payload + bytes(-len(payload) % 4)


class Mailbox:
    def __init__(self, backend, device, route, chunk=CHUNK, unpack=unpack_runs, *,
                 compact_replies=False, full_output_drain=False, batch_input=None):
        maximum = AV11_COMPACT_MAX_CHUNK if compact_replies and route == b"AV11" else 0xffff
        if not 1 <= chunk <= maximum:
            raise ValueError("Stream chunk exceeds the selected descriptor mode")
        if batch_input is not None and (batch_input not in ("aggregate", "separate") or
                                        route != b"AV11" or not compact_replies):
            raise ValueError("Input batching requires compact AV11 replies")
        self.backend = backend
        self.device = device
        self.route = route
        self.chunk = chunk
        self.unpack = unpack
        self.compact_replies = compact_replies
        self.full_output_drain = full_output_drain
        self.batch_input = batch_input
        self.sequence = None
        self.exchanges = 0
        self.last_wire_bytes = 0
        self.last_payload_windows = 0

    def exchange(self, payload=b"", *, last=False, reset=False, trace=False, profile=False,
                 timing=None, full_reply=False, prefix=()):
        controls = sum((reset, trace, profile))
        if len(payload) > self.chunk or (last and not payload) or (controls and payload) or controls > 1:
            raise ValueError("Invalid stream request")
        qualifiers = (LAST if last else 0) | (RESET if reset else 0)
        qualifiers |= (TRACE if trace else 0) | (PROFILE if profile else 0)
        reply_size = SHORT_REPLY if self.compact_replies and not controls and not full_reply else REPLY
        if reply_size == SHORT_REPLY:
            qualifiers |= SHORT
        request = stream_request(payload, qualifiers)
        if prefix:
            if not self.batch_input or not last or controls:
                raise ValueError("Batched input must end in a checked picture request")
            if self.batch_input == "separate":
                for part in prefix:
                    start = time.monotonic_ns() if timing is not None else 0
                    status, transferred = self.backend.write(self.device, part, 3000)
                    if (status, transferred) != (0, len(part)):
                        raise RuntimeError(f"FT601 batch write status {status}, transferred {transferred}/{len(part)} bytes")
                    if timing is not None:
                        timing.phases.extend((time.monotonic_ns() - start, 0))
                        timing.request_bytes += transferred
            else:
                request = b"".join((*prefix, request))
        reply = transact(self.backend, self.device, request, reply_size,
                         phase_times=timing.phases if timing is not None else None)
        if timing is not None:
            timing.last_reply_ns = time.monotonic_ns()
            timing.request_bytes += len(request)
            timing.reply_bytes += len(reply)
        route, flags, count, sequence = FOOTER.unpack_from(reply, reply_size - FOOTER.size)
        if route != self.route or flags & ~31 or count > reply_size - FOOTER.size:
            raise RuntimeError(f"Invalid stream footer {route!r}, {flags:#x}, {count}")
        if self.sequence is not None and sequence != (self.sequence + 1) & 0xffffffff:
            raise RuntimeError(f"Out-of-sequence window {sequence} after {self.sequence}")
        self.sequence = sequence
        self.exchanges += 1
        if flags & PROTOCOL_ERROR:
            raise RuntimeError("FPGA rejected the stream descriptor")
        return flags, reply[:count]

    def reset(self):
        flags, data = self.exchange(reset=True)
        if flags != ONLINE or data:
            raise RuntimeError(f"Stream reset failed ({flags:#x}, {len(data)} bytes)")

    def profile(self):
        flags, data = self.exchange(profile=True)
        if flags != ONLINE or len(data) != PROFILE_REPLY.size:
            raise RuntimeError(f"Invalid device profile ({flags:#x}, {len(data)} bytes)")
        magic, *counters = PROFILE_REPLY.unpack(data)
        if magic != b"PRF1":
            raise RuntimeError(f"Invalid device profile tag {magic!r}")
        return dict(zip(PROFILE_COUNTERS, counters))

    def picture(self, source, timing=None):
        if not 1 <= len(source) <= MAX_PICTURE:
            raise ValueError("Invalid source access-unit size")
        at = 0
        pending = False
        payload_windows = 0
        result = bytearray()
        prefix = []
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            length = 0 if pending else min(len(source) - at, self.chunk)
            # Send any one-to-three-byte tail in a separate byte-count request.
            if length > 0xffff:
                length &= ~3
            chunk = source[at:at + length]
            at += len(chunk)
            last = bool(chunk) and at == len(source)
            if self.batch_input and chunk and not last:
                prefix.append(stream_request(chunk, AV11_NO_REPLY))
                continue
            flags, payload = self.exchange(chunk, last=last, timing=timing, prefix=prefix,
                                           full_reply=self.full_output_drain and bool(result))
            prefix.clear()
            result.extend(payload)
            payload_windows += bool(payload)
            if len(result) > (3 * MAX_PICTURE if self.route == b"AVR1" else MAX_PICTURE):
                raise RuntimeError("FPGA output exceeded the picture limit")
            if not (flags & ONLINE):
                raise RuntimeError("FPGA route unavailable")
            if flags & CODEC_ERROR:
                if flags & END:
                    raise RuntimeError("FPGA marked an invalid picture complete")
                raise CodecRejected(f"FPGA rejected the picture after receiving {at} bytes")
            pending = bool(flags & PENDING)
            if flags & END:
                if pending or at != len(source) or not result:
                    raise RuntimeError("FPGA completed an incomplete request")
                self.last_wire_bytes = len(result)
                self.last_payload_windows = payload_windows
                if self.route != b"AVR1":
                    return bytes(result)
                if timing is not None:
                    unpack_start = time.monotonic_ns()
                output = self.unpack(result)
                if timing is not None:
                    timing.unpack_ns = time.monotonic_ns() - unpack_start
                return output
        raise TimeoutError("Timed out waiting for a complete picture")


def load_fixture(directory, codec):
    if codec == "prores_av1_stream":
        return packets(directory, "prores", input_limit=MAX_PICTURE, output_limit=MAX_PICTURE)
    source_extension = "h264" if codec == "avc_hevc" else "prores"
    inputs = [path.read_bytes() for path in sorted(directory.glob(f"packet-*.{source_extension}"))]
    if codec == "avc_hevc":
        vps = bytes.fromhex("000000014001")
        stream = (directory / "reference.hevc").read_bytes()
        segments = stream.split(vps)
        if segments[0]:
            raise ValueError("HEVC reference does not start with a VPS")
        expected = [vps + segment for segment in segments[1:]]
    else:
        expected = [path.read_bytes() for path in sorted(directory.glob("packet-*.h264"))]
    if not inputs or len(inputs) != len(expected):
        raise ValueError("Fixture input and output counts differ")
    return zip(inputs, expected)


def verify_raster(decoder, input_format, capture, raster, fixture_count, count, frame_bytes):
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-c:v", decoder,
        "-f", input_format, "-i", capture, "-pix_fmt", "nv12", "-f", "rawvideo", "pipe:1",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as stock:
        for index in range(count):
            reference_at = index % fixture_count * frame_bytes
            if stock.stdout.read(frame_bytes) != raster[reference_at:reference_at + frame_bytes]:
                raise ValueError(f"{decoder} picture {index + 1} differs from the pixel oracle")
        if stock.stdout.read(1) or stock.wait():
            raise RuntimeError(f"{decoder} produced extra pictures or failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", choices=ROUTES)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--pixels", type=Path, help="visible 1080p NV12 oracle")
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--test-rejection", action="store_true")
    parser.add_argument("--trace", type=Path, help="save the fixed Boat block trace from the wide image")
    parser.add_argument("--count", type=int, help="number of pictures, cycling through the fixture")
    parser.add_argument("--fps", type=float, help="target cadence and per-picture deadline")
    parser.add_argument("--playout-ms", type=float, help="release-to-readable deadline in ms, defaults to one frame period")
    parser.add_argument("--chunk", type=int, help="input bytes per exchange")
    parser.add_argument("--unpacker", type=Path, help="optional native stream unpacker shared object")
    parser.add_argument("--compact-replies", action="store_true",
                        help="use 1 KiB picture replies on the fast-ingress AV11 image")
    parser.add_argument("--full-output-drain", action="store_true",
                        help="switch to 16 KiB replies once a picture starts returning data")
    parser.add_argument("--batch-input", choices=("aggregate", "separate"),
                        help="use silent intermediate chunks on an AV11 batched burst image")
    parser.add_argument("--observe-host", action="store_true",
                        help="include host release, FT601, unpack and capture timing in replay JSON")
    parser.add_argument("--device-profile", action="store_true",
                        help="on a profiling image, read FPGA cycle counters with a separate exchange after each picture")
    args = parser.parse_args()
    hevc = args.codec == "avc_hevc"
    av1 = args.codec == "prores_av1_stream"
    if args.full_output_drain and not args.compact_replies:
        parser.error("--full-output-drain requires --compact-replies")
    if args.batch_input and not args.compact_replies:
        parser.error("--batch-input requires --compact-replies")
    if args.compact_replies and not av1:
        parser.error("--compact-replies requires prores_av1_stream")
    if args.compact_replies:
        max_chunk = AV11_COMPACT_MAX_CHUNK
    else:
        max_chunk = PRORES_CHUNK if av1 or args.codec == "prores_avc_fast" else CHUNK
    chunk = (PRORES_CHUNK if av1 else CHUNK) if args.chunk is None else args.chunk
    if not 0 < chunk <= max_chunk:
        parser.error(f"chunk must be in 1..{max_chunk}")
    fixtures = list(load_fixture(args.fixture, args.codec))
    oracle_digests = [sha256(expected) for _, expected in fixtures]
    count = len(fixtures) if args.count is None else args.count
    if count < 1 or (args.fps is not None and (not math.isfinite(args.fps) or args.fps <= 0)):
        parser.error("count and fps must be positive")
    playout_ns = None
    if args.playout_ms is not None:
        if args.fps is None or not math.isfinite(args.playout_ms) or args.playout_ms <= 0:
            parser.error("--playout-ms requires --fps and a positive finite budget")
        playout_ns = round(args.playout_ms * NS_PER_MS)
    if args.trace and (args.codec != "prores_avc_fast" or count != 1):
        parser.error("the fixed block trace requires one ProRes picture on the wide image")
    if args.device_profile and args.codec not in ("prores_avc_fast", "prores_av1_stream"):
        parser.error("device profiling requires a ProRes profiling image")
    if not av1 and count > len(fixtures) and len(fixtures) % 2:
        parser.error("cycling requires an even number of pictures to preserve AVC IDR parity")
    unpack = native_unpacker(args.unpacker) if args.unpacker else unpack_runs
    input_format = "obu" if av1 else "hevc" if hevc else "h264"
    decoders = AV1_DECODERS if av1 else (input_format,)
    raster = None
    fixture_hashes = None
    frame_bytes = 1920 * 1080 * 3 // 2
    if av1 and args.pixels is None:
        fixture_hashes = frame_hashes(AV1_DECODERS[0], args.fixture / "expected.obu")
        if len(fixture_hashes) != len(fixtures):
            raise ValueError("AV1 decoder returned an unexpected fixture frame count")
    else:
        pixels = args.pixels or args.fixture / ("source.nv12" if hevc else "decoded.nv12")
        raster = pixels.read_bytes()
        if len(raster) != frame_bytes * len(fixtures):
            raise ValueError("Visible pixel oracle has the wrong extent")
    missed = 0
    completions = []
    timing_records = []

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    with args.capture.open("xb") as capture:
        session.open()
        try:
            mailbox = Mailbox(backend, session.device, ROUTES[args.codec], chunk, unpack,
                              compact_replies=args.compact_replies, full_output_drain=args.full_output_drain,
                              batch_input=args.batch_input)
            deadline = time.monotonic() + 8
            while True:
                flags, _ = mailbox.exchange()
                if flags & ONLINE:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("FPGA route did not come online")
                time.sleep(0.025)
            mailbox.reset()
            if args.test_rejection:
                source = fixtures[0][0]
                try:
                    mailbox.picture(source[:len(source) // 2])
                except CodecRejected as error:
                    print(json.dumps({"test": "truncated", "rejected": True, "message": str(error)}))
                else:
                    raise RuntimeError("Truncated input produced a complete picture")
                mailbox.reset()
            origin = time.monotonic_ns()
            for index in range(count):
                fixture_index = index % len(fixtures)
                source, expected = fixtures[fixture_index]
                release = picture_deadline = None
                if args.fps:
                    release = origin + int(index * NS_PER_SECOND / args.fps)
                    picture_deadline = (release + playout_ns if playout_ns is not None else
                                        origin + int((index + 1) * NS_PER_SECOND / args.fps))
                    delay = (release - time.monotonic_ns()) / NS_PER_SECOND
                    if delay > 0:
                        time.sleep(delay)
                timing = TransferTiming() if args.observe_host else None
                exchange_at = mailbox.exchanges
                submit = time.monotonic_ns()
                output = mailbox.picture(source, timing)
                complete = time.monotonic_ns()
                capture.write(output)
                if timing is not None:
                    captured = time.monotonic_ns()
                output_windows = mailbox.exchanges - exchange_at
                if args.trace:
                    flags, trace = mailbox.exchange(trace=True)
                    if flags != ONLINE or len(trace) != 260 or struct.unpack_from("<I", trace)[0] != 3:
                        raise RuntimeError("Boat block trace missing or incomplete")
                    with args.trace.open("xb") as trace_file:
                        trace_file.write(trace)
                device_profile = mailbox.profile() if args.device_profile else None
                matched = output == expected
                completions.append(complete)
                if picture_deadline is not None and complete > picture_deadline:
                    missed += 1
                record = {"picture": index + 1, "input_bytes": len(source), "output_bytes": len(output),
                          "seconds": round((complete - submit) / NS_PER_SECOND, 4),
                          "windows": output_windows, "wire_payload_bytes": mailbox.last_wire_bytes,
                          "sha256": oracle_digests[fixture_index] if matched else sha256(output)}
                if av1:
                    record["output_payload_windows"] = mailbox.last_payload_windows
                if device_profile is not None:
                    record["device_profile_cycles"] = device_profile
                if timing is not None:
                    observation = {
                        "scheduled_release_ns": release - origin if release is not None else None,
                        "deadline_ns": picture_deadline - origin if picture_deadline is not None else None,
                        "submit_ns": submit - origin,
                        "last_reply_ns": timing.last_reply_ns - origin,
                        "host_readable_ns": complete - origin,
                        "capture_return_ns": captured - origin,
                        "submit_delay_ns": submit - release if release is not None else None,
                        "round_trip_ns": complete - submit,
                        "release_to_output_ns": complete - release if release is not None else None,
                        "ft601_write_ns": sum(timing.phases[::2]),
                        "ft601_read_wait_ns": sum(timing.phases[1::2]),
                        "ft601_request_bytes": timing.request_bytes,
                        "ft601_reply_bytes": timing.reply_bytes,
                        "unpack_ns": timing.unpack_ns,
                        "capture_write_ns": captured - complete,
                    }
                    timing_records.append(observation)
                    record["host_timing"] = observation
                if matched or device_profile is not None:
                    print(json.dumps(record))
                if not matched:
                    raise ValueError(f"Picture {index + 1} differs from oracle "
                                     f"({len(output)} vs {len(expected)} bytes, SHA-256 {record['sha256']})")
        finally:
            session.close()
    for decoder in decoders:
        if fixture_hashes is None:
            verify_raster(decoder, input_format, args.capture, raster, len(fixtures), count, frame_bytes)
        elif frame_hashes(decoder, args.capture) != [fixture_hashes[i % len(fixtures)] for i in range(count)]:
            raise ValueError(f"{decoder} decoded frames differ from the AV1 oracle")
    fps = ((count - 1) * NS_PER_SECOND / (completions[-1] - completions[0])) if count > 1 else None
    summary = {"codec": args.codec, "pictures": count, "capture_bytes": args.capture.stat().st_size,
               "verified_pixels": frame_bytes * count, "fps": fps,
               "missed_deadlines": missed if args.fps else None}
    if playout_ns is not None:
        summary["playout_budget_ms"] = playout_ns / NS_PER_MS
    if av1:
        summary["verified_decoders"] = decoders
    if args.observe_host:
        summary["host_timing_ms"] = timing_summary(timing_records)
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
