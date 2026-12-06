"""Read the SCU200 AVC1 self-test record and verify its Annex B byte count and CRC."""

import argparse
import os
from pathlib import Path
import select
import struct
import sys
import termios
import time
import tty
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from avc_fixture import COLUMNS, ROWS, escape, headers, packed, ue


def expected_record():
    pattern = bytes([0, 0, 0, 1, 2, 0, 0, 3, 4, 0, 0, 139, 140, 141, 142, 143])
    prefix, slice_header = headers()
    block = pattern * (384 // len(pattern))
    first = packed(slice_header + ue(25)) + block
    following = packed(ue(25)) + block
    data = prefix + escape(first + following * (COLUMNS * ROWS - 1) + b"\x80")
    return struct.pack("<4sBII", b"AVC1", 1, len(data), zlib.crc32(data))


def read_reply(path, timeout):
    result = bytearray()
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    with os.fdopen(fd, "r+b", buffering=0) as serial:
        settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd, termios.TCSANOW)
            config = termios.tcgetattr(fd)
            config[2] &= ~(termios.CSTOPB | termios.CRTSCTS)
            config[2] |= termios.CLOCAL | termios.CREAD
            config[4] = config[5] = termios.B115200
            termios.tcsetattr(fd, termios.TCSANOW, config)
            termios.tcflush(fd, termios.TCIOFLUSH)
            serial.write(b"T")
            deadline = time.monotonic() + timeout
            while len(result) < 13:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                    raise TimeoutError(f"SCU200 UART reply stopped at {len(result)} bytes")
                received = serial.read(13 - len(result))
                if not received:
                    raise OSError("SCU200 UART closed")
                result.extend(received)
            return bytes(result)
        finally:
            termios.tcsetattr(fd, termios.TCSANOW, settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uart", nargs="?", type=Path, help="SCU200 UARTB device")
    args = parser.parse_args()
    expected = expected_record()
    if args.uart is not None:
        reply = read_reply(args.uart, 5)
        if reply != expected:
            raise SystemExit(f"AVC UART mismatch: got {reply.hex()}, expected {expected.hex()}")
    name, status, length, crc = struct.unpack("<4sBII", expected)
    label = "SCU200_AVC_UART_PASS" if args.uart is not None else "SCU200_AVC_UART_EXPECT"
    print(f"{label} format={name.decode()} status={status} bytes={length} crc32={crc:08x}")


if __name__ == "__main__":
    main()
