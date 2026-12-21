#!/usr/bin/env python3
"""Compare a generated simulation frame with one board frame, or test the parser offline."""
import argparse
import fcntl
import os
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "host"), str(ROOT / "tests")]
import generate_input
import lpc7
import validate

FRAME_ID = 0x34567890ffff0000
DEVICE = "/dev/lpc7-0000:07:00.0"


def check_equal(expected, actual):
    # Different arbitration can change record order and timestamps.
    _, _, sizes, qs, streams = validate.parse(actual, FRAME_ID)
    if (sizes, qs, streams) != expected[2:]:
        raise ValueError("lane lengths, quantizers or AV1 bytes differ from simulation")


def offline(envelope, expected):
    """Split mixed records, then exercise the same reassembly used after a board read."""
    _, used, _ = struct.unpack_from("<IIQ", envelope, len(envelope) - 16)
    footer = envelope[used - 64:used]
    pilot_bytes = bytearray()
    upper_bytes = bytearray()
    for start in range(0, used - 64, 136):
        if envelope[start] == 4:
            pilot_bytes.extend(envelope[start + 8:start + 136])
        else:
            upper_bytes.extend(envelope[start:start + 136])
    upper_bytes.extend(footer)
    trailer = struct.pack("<IIQ", validate.TRAILER_MAGIC, len(upper_bytes), 0)
    upper = lpc7.Upper(FRAME_ID, 0, bytes(upper_bytes).ljust(len(envelope) - 16, b"\0") + trailer)
    pilot = lpc7.Pilot(FRAME_ID, 1, expected[3][3], bytes(pilot_bytes[:expected[2][3]]))
    check_equal(expected, lpc7.compatible_envelope(upper, pilot))
    for offset in (0, used - 64, used - 12, used - 1, len(envelope) - 16):
        damaged = bytearray(envelope)
        damaged[offset] ^= 0x80
        try:
            validate.parse(damaged, FRAME_ID)
        except ValueError:
            continue
        raise ValueError(f"corruption accepted at offset {offset}")
    print("PASS offline split reassembly and malformed envelope rejection")


def check_board(mode, source, expected):
    fd = os.open(DEVICE, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        fcntl.ioctl(fd, lpc7.LPC7_RESET)
        frame = lpc7.submit(fd, source, FRAME_ID, split=mode == "split")
        if mode == "split":
            pilot = lpc7.read_pilot(fd, FRAME_ID)
            if pilot is None:
                raise ValueError("uncommitted pilot after upper completion")
            n = len(pilot.tile)
            expected_bytes = lpc7.ENVELOPE_BYTES + 128 + 128 * ((n + 127) // 128 + (n - 1) // 512)
            packet = lpc7.compatible_envelope(frame, pilot)
        else:
            expected_bytes = lpc7.ENVELOPE_BYTES
            packet = frame.envelope
        if frame.c2h_words * 4 != expected_bytes:
            raise ValueError("unexpected device transfer size")
        check_equal(expected, packet)
    finally:
        os.close(fd)
    print(f"PASS {mode} board output matches four simulated AV1 packets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", choices=("mixed", "split"),
                        help="reset and test the already configured reference endpoint")
    args = parser.parse_args()
    directory = ROOT / "build" / "sim"
    source = bytes(generate_input.generate())
    if (directory / "input.tiled").read_bytes() != source:
        raise ValueError("simulation payload differs from the current synthetic input")
    reference = (directory / "result.envelopes").read_bytes()
    expected = validate.parse(reference, FRAME_ID)
    offline(reference, expected)
    if args.board:
        check_board(args.board, source, expected)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f"Check failed: {exc}")
