#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Replay large diagnostic I_PCM access units over the Avant-E FT601."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import time

from demo import sha256, transact

CHUNK = 8192
REPLY = 16384
FOOTER = struct.Struct("<4sIII")
END, PENDING, CODEC_ERROR, ONLINE, PROTOCOL_ERROR = (1 << bit for bit in range(5))
LAST, RESET = 1 << 16, 1 << 17
MAX_PICTURE = 5 * 1024 * 1024


class CodecRejected(ValueError):
    pass


class Mailbox:
    def __init__(self, backend, device, route):
        self.backend = backend
        self.device = device
        self.route = route
        self.sequence = None
        self.exchanges = 0

    def exchange(self, payload=b"", *, last=False, reset=False):
        if len(payload) > CHUNK or (last and not payload) or (reset and payload):
            raise ValueError("Invalid stream request")
        descriptor = len(payload) | (LAST if last else 0) | (RESET if reset else 0)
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
            chunk = b"" if pending else source[at:at + CHUNK]
            at += len(chunk)
            flags, payload = self.exchange(chunk, last=bool(chunk) and at == len(source))
            result.extend(payload)
            if len(result) > MAX_PICTURE:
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
                return bytes(result)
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
    parser.add_argument("codec", choices=("avc_hevc", "prores_avc"))
    parser.add_argument("fixture", type=Path)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--pixels", type=Path, help="visible 1080p NV12 oracle")
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--test-rejection", action="store_true")
    args = parser.parse_args()
    hevc = args.codec == "avc_hevc"
    fixtures = list(load_fixture(args.fixture, args.codec))
    pixels = args.pixels or args.fixture / ("source.nv12" if hevc else "decoded.nv12")
    raster = pixels.read_bytes()

    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    with args.capture.open("xb") as capture:
        session.open()
        try:
            mailbox = Mailbox(backend, session.device, b"HVC1" if hevc else b"AVC1")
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
            for index, (source, expected) in enumerate(fixtures):
                start = time.monotonic()
                exchange_at = mailbox.exchanges
                output = mailbox.picture(source)
                duration = time.monotonic() - start
                capture.write(output)
                if output != expected:
                    raise ValueError(f"Picture {index + 1} differs from oracle "
                                     f"({len(output)} vs {len(expected)} bytes, SHA-256 {sha256(output)})")
                print(json.dumps({"picture": index + 1, "input_bytes": len(source), "output_bytes": len(output),
                                  "seconds": round(duration, 4), "windows": mailbox.exchanges - exchange_at,
                                  "sha256": sha256(output)}))
        finally:
            session.close()
    decoder = "hevc" if hevc else "h264"
    decoded = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-c:v", decoder,
        "-f", decoder, "-i", args.capture, "-pix_fmt", "nv12", "-f", "rawvideo", "pipe:1",
    ])
    if decoded != raster:
        raise ValueError("Stock-decoded 1080p pixels differ from the oracle")
    print(json.dumps({"codec": args.codec, "pictures": len(fixtures),
                      "capture_bytes": args.capture.stat().st_size, "verified_pixels": len(decoded)}))


if __name__ == "__main__":
    main()
