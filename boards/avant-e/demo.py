#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
"""Prepare, replay and verify the Avant-E Transcodium IDR-only demo."""

import argparse
import hashlib
import json
from pathlib import Path
import secrets
import struct
import subprocess
import time

FIXTURES = Path(__file__).resolve().parents[2] / "benchmarks/agilex5/fixtures"
RESPONSE_BYTES = 8192
FOOTER = struct.Struct("<4sII")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fixture_pictures(*, idr_only=False):
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    hevc = (FIXTURES / "spatial-15.hevc").read_bytes()
    av1 = (FIXTURES / "spatial-15.obu").read_bytes()
    if sha256(hevc) != manifest["input_sha256"] or sha256(av1) != manifest["board_output_sha256"]:
        raise ValueError("Agilex 5 fixture digest mismatch")
    hevc_at = av1_at = 0
    for index, frame in enumerate(manifest["frames"]):
        hevc_end = hevc_at + frame["input_bytes"]
        av1_end = av1_at + frame["output_bytes"]
        if not idr_only or index % 3 == 0:  # The fixture uses closed IDR/P/P GOPs.
            yield index, hevc[hevc_at:hevc_end], av1[av1_at:av1_end], frame["output_i420_sha256"]
        hevc_at, av1_at = hevc_end, av1_end
    if (hevc_at, av1_at) != (len(hevc), len(av1)):
        raise ValueError("fixture access-unit lengths do not cover input and output")


def idr_pictures():
    return fixture_pictures(idr_only=True)


def verify(path, ffmpeg, *, gop=False):
    pictures = list(fixture_pictures(idr_only=not gop))
    actual = path.read_bytes()
    expected = b"".join(picture[2] for picture in pictures)
    if actual != expected:
        raise ValueError(f"AV1 bitstream differs from archived bytes ({len(actual)} vs {len(expected)} bytes)")
    expected_reconstruction = [picture[3] for picture in pictures]
    for decoder in ("libdav1d", "libaom-av1"):
        hashes = subprocess.check_output(
            [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-c:v", decoder,
             "-f", "obu", "-i", path, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p",
             "-f", "framehash", "-hash", "sha256", "pipe:1"], text=True
        )
        actual_reconstruction = [line.rsplit(",", 1)[-1].strip() for line in hashes.splitlines()
                                 if line and not line.startswith("#")]
        if actual_reconstruction != expected_reconstruction:
            raise ValueError(f"{decoder} reconstructed frame digests differ from the archived reference")
    print(json.dumps({"pictures": len(pictures), "av1_bytes": len(actual), "sha256": sha256(actual),
                      "verified_decoders": ["libdav1d", "libaom-av1"]}))


def transact(backend, device, request, size, *, phase_times=None):
    if phase_times is not None:
        start = time.monotonic_ns()
    status, count = backend.write(device, request, 3000)
    if (status, count) != (0, len(request)):
        raise RuntimeError(f"FT601 write status {status}, transferred {count}/{len(request)} bytes")
    if phase_times is not None:
        wrote = time.monotonic_ns()
    status, data, count = backend.read(device, size, 5000)
    if phase_times is not None:
        phase_times.extend((wrote - start, time.monotonic_ns() - wrote))
    if (status, count, len(data)) != (0, size, size):
        raise RuntimeError(f"FT601 read status {status}, transferred {count}/{size} bytes")
    return data



def picture_request(index, payload, *, gop=False):
    command = (b"GOP0" if index % 3 == 0 else b"GOP+") if gop else b"HEVC"
    request = struct.pack("<4sI", command, len(payload)) + payload
    return request + b"\0" * (-len(request) % 4)


def validate_picture(reply, index, expected):
    magic, status, length = FOOTER.unpack_from(reply, RESPONSE_BYTES - FOOTER.size)
    if magic != b"TCV1" or status != 0 or length > RESPONSE_BYTES - FOOTER.size:
        raise RuntimeError(f"picture {index} returned magic {magic!r}, status 0x{status:02x}, length {length}")
    obu = reply[:length]
    if obu != expected:
        raise ValueError(f"picture {index} differs from the archived AV1 reference")
    return obu


def wait_for_ddr(backend, device):
    deadline = time.monotonic() + 6
    while True:
        status, = struct.unpack("<I", transact(backend, device, b"DDR?\0\0\0\0", 4))
        if status >> 16 != 0x4452:
            raise RuntimeError(f"GOP image status signature mismatch: {status:#x}")
        if status & 1:
            print(json.dumps({"lpddr4_ready": True, "status": hex(status)}))
            return
        if status & 8 or (status >> 4) & 7 == 6 or time.monotonic() >= deadline:
            raise RuntimeError(f"LPDDR4 initialization failed or timed out: {status:#x}")
        time.sleep(.025)


def run_hardware(args):
    # Use the archived Linux SDK adapter and the same serial-keyed ownership lock.
    from ft601_transport.backend import D3XXBackend
    from ft601_transport.session import Session

    backend = D3XXBackend()
    session = Session(backend, expected_identity=args.serial)
    session.open()
    try:
        print(json.dumps({"serial": session.identity, "configuration": session.configuration}))
        if args.mode == "probe":
            return
        for token in [bytes.fromhex("01234567"), bytes.fromhex("89abcdef"),
                      bytes.fromhex("00000000"), bytes.fromhex("ffffffff"), secrets.token_bytes(4)]:
            if transact(backend, session.device, b"ECHO" + token, 4) != token:
                raise RuntimeError(f"FT601 echo mismatch for {token.hex()}")
        print("Five FT601 echo transactions matched")
        if args.mode == "echo":
            return
        gop = args.mode == "gop"
        pictures = list(fixture_pictures(idr_only=not gop))
        if gop:
            wait_for_ddr(backend, session.device)
            # A standalone IDR closes any previous session, even on repeated
            # invocations. Then check orphan rejection and interrupted recovery.
            index, payload, expected, _ = pictures[0]
            standalone = transact(backend, session.device, picture_request(index, payload), RESPONSE_BYTES)
            validate_picture(standalone, index, expected)
            index, payload, _, _ = pictures[1]
            orphan = transact(backend, session.device, picture_request(index, payload, gop=True),
                              RESPONSE_BYTES)
            if FOOTER.unpack_from(orphan, RESPONSE_BYTES - FOOTER.size) != (b"TCV1", 0xe6, 0):
                raise RuntimeError("orphan P request did not receive the expected rejection")
            for index, payload, expected, _ in pictures[:2]:
                reply = transact(backend, session.device, picture_request(index, payload, gop=True),
                                 RESPONSE_BYTES)
                validate_picture(reply, index, expected)
            print("Orphan P rejection and the first two pictures of a deliberately interrupted GOP passed")
        payloads = []
        for index, hevc, expected, _ in pictures:
            request = picture_request(index, hevc, gop=gop)
            started = time.monotonic()
            result = transact(backend, session.device, request, RESPONSE_BYTES)
            elapsed = time.monotonic() - started
            obu = validate_picture(result, index, expected)
            length = len(obu)
            payloads.append(obu)
            print(json.dumps({"picture": index, "hevc_bytes": len(hevc), "av1_bytes": length,
                              "usb_roundtrip_ms": round(elapsed * 1000, 3), "sha256": sha256(obu)}))
        with args.path.open("xb") as out:
            out.write(b"".join(payloads))
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "prepare-gop", "verify", "verify-gop", "probe", "echo", "run", "gop"])
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--serial", default="000000000001")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    if (args.mode in ("prepare", "prepare-gop", "verify", "verify-gop", "run", "gop")) != (args.path is not None):
        parser.error("prepare and prepare-gop take a directory; verify, verify-gop, run and gop take an OBU path")
    if args.mode in ("prepare", "prepare-gop"):
        args.path.mkdir(parents=True, exist_ok=False)
        for index, hevc, av1, _ in fixture_pictures(idr_only=args.mode == "prepare"):
            (args.path / f"{index:02d}.hevc").write_bytes(hevc)
            (args.path / f"{index:02d}.obu").write_bytes(av1)
    elif args.mode in ("verify", "verify-gop"):
        verify(args.path, args.ffmpeg, gop=args.mode == "verify-gop")
    else:
        if args.mode in ("run", "gop") and args.path.exists():
            raise FileExistsError(args.path)
        run_hardware(args)


if __name__ == "__main__":
    main()
