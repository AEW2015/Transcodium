#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Replay large diagnostic I_PCM access units over the Avant-E FT601."""

import argparse
import ctypes
import json
import math
from pathlib import Path
import struct
import subprocess
import time

from demo import sha256, transact

CHUNK = 8192
REPLY = 16384
FOOTER = struct.Struct("<4sIII")
END, PENDING, CODEC_ERROR, ONLINE, PROTOCOL_ERROR = (1 << bit for bit in range(5))
LAST, RESET, TRACE = 1 << 16, 1 << 17, 1 << 18
MAX_PICTURE = 5 * 1024 * 1024


class CodecRejected(ValueError):
    pass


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


class Mailbox:
    def __init__(self, backend, device, route, chunk=CHUNK, unpack=unpack_runs):
        self.backend = backend
        self.device = device
        self.route = route
        self.chunk = chunk
        self.unpack = unpack
        self.sequence = None
        self.exchanges = 0
        self.last_wire_bytes = 0

    def exchange(self, payload=b"", *, last=False, reset=False, trace=False):
        if len(payload) > self.chunk or (last and not payload) or ((reset or trace) and payload) or (reset and trace):
            raise ValueError("Invalid stream request")
        descriptor = len(payload) | (LAST if last else 0) | (RESET if reset else 0) | (TRACE if trace else 0)
        request = struct.pack("<4sI", b"XFR1", descriptor) + payload + bytes(-len(payload) % 4)
        reply = transact(self.backend, self.device, request, REPLY)
        route, flags, count, sequence = FOOTER.unpack_from(reply, REPLY - FOOTER.size)
        if route != self.route or flags & ~31 or count > REPLY - FOOTER.size:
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

    def picture(self, source):
        if not 1 <= len(source) <= MAX_PICTURE:
            raise ValueError("Invalid source access-unit size")
        at = 0
        pending = False
        result = bytearray()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            chunk = b"" if pending else source[at:at + self.chunk]
            at += len(chunk)
            flags, payload = self.exchange(chunk, last=bool(chunk) and at == len(source))
            result.extend(payload)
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
                return self.unpack(result) if self.route == b"AVR1" else bytes(result)
        raise TimeoutError("Timed out waiting for a complete picture")


def load_fixture(directory, codec):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", choices=("avc_hevc", "prores_avc", "prores_avc_fast"))
    parser.add_argument("fixture", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--pixels", type=Path, help="visible 1080p NV12 oracle")
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--test-rejection", action="store_true")
    parser.add_argument("--trace", type=Path, help="save the fixed Boat block trace from the wide image")
    parser.add_argument("--count", type=int, help="number of pictures, cycling through the fixture")
    parser.add_argument("--fps", type=float, help="target cadence and per-picture deadline")
    parser.add_argument("--chunk", type=int, default=CHUNK, help="input bytes per exchange")
    parser.add_argument("--unpacker", type=Path, help="optional native stream unpacker shared object")
    args = parser.parse_args()
    hevc = args.codec == "avc_hevc"
    max_chunk = 32768 if args.codec == "prores_avc_fast" else CHUNK
    if not 0 < args.chunk <= max_chunk:
        parser.error(f"chunk must be in 1..{max_chunk}")
    fixtures = list(load_fixture(args.fixture, args.codec))
    oracle_digests = [sha256(expected) for _, expected in fixtures]
    count = len(fixtures) if args.count is None else args.count
    if count < 1 or (args.fps is not None and (not math.isfinite(args.fps) or args.fps <= 0)):
        parser.error("count and fps must be positive")
    if args.trace and (args.codec != "prores_avc_fast" or count != 1):
        parser.error("the fixed block trace requires one ProRes picture on the wide image")
    if count > len(fixtures) and len(fixtures) % 2:
        parser.error("cycling requires an even number of pictures to preserve AVC IDR parity")
    routes = {"avc_hevc": b"HVC1", "prores_avc": b"AVC1", "prores_avc_fast": b"AVR1"}
    unpack = native_unpacker(args.unpacker) if args.unpacker else unpack_runs
    pixels = args.pixels or args.fixture / ("source.nv12" if hevc else "decoded.nv12")
    raster = pixels.read_bytes()
    frame_bytes = 1920 * 1080 * 3 // 2
    if len(raster) != frame_bytes * len(fixtures):
        raise ValueError("Visible pixel oracle has the wrong extent")
    missed = 0
    completions = []

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    with args.capture.open("xb") as capture:
        session.open()
        try:
            mailbox = Mailbox(backend, session.device, routes[args.codec], args.chunk, unpack)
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
            origin = time.monotonic()
            for index in range(count):
                fixture_index = index % len(fixtures)
                source, expected = fixtures[fixture_index]
                if args.fps:
                    delay = origin + index / args.fps - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                start = time.monotonic()
                exchange_at = mailbox.exchanges
                output = mailbox.picture(source)
                complete = time.monotonic()
                duration = complete - start
                capture.write(output)
                if args.trace:
                    flags, trace = mailbox.exchange(trace=True)
                    if flags != ONLINE or len(trace) != 260 or struct.unpack_from("<I", trace)[0] != 3:
                        raise RuntimeError("Boat block trace missing or incomplete")
                    with args.trace.open("xb") as trace_file:
                        trace_file.write(trace)
                if output != expected:
                    raise ValueError(f"Picture {index + 1} differs from oracle "
                                     f"({len(output)} vs {len(expected)} bytes, SHA-256 {sha256(output)})")
                completions.append(complete)
                if args.fps and complete > origin + (index + 1) / args.fps:
                    missed += 1
                print(json.dumps({"picture": index + 1, "input_bytes": len(source), "output_bytes": len(output),
                                  "seconds": round(duration, 4), "windows": mailbox.exchanges - exchange_at,
                                  "wire_payload_bytes": mailbox.last_wire_bytes,
                                  "sha256": oracle_digests[fixture_index]}))
        finally:
            session.close()
    decoder = "hevc" if hevc else "h264"
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-c:v", decoder,
        "-f", decoder, "-i", args.capture, "-pix_fmt", "nv12", "-f", "rawvideo", "pipe:1",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as stock:
        for index in range(count):
            reference_at = index % len(fixtures) * frame_bytes
            if stock.stdout.read(frame_bytes) != raster[reference_at:reference_at + frame_bytes]:
                raise ValueError(f"Stock-decoded picture {index + 1} differs from the pixel oracle")
        if stock.stdout.read(1) or stock.wait():
            raise RuntimeError("Stock decoder produced extra pictures or failed")
    fps = ((count - 1) / (completions[-1] - completions[0])) if count > 1 else None
    print(json.dumps({"codec": args.codec, "pictures": count, "capture_bytes": args.capture.stat().st_size,
                      "verified_pixels": frame_bytes * count, "fps": fps,
                      "missed_deadlines": missed if args.fps else None}))


if __name__ == "__main__":
    main()
