#!/usr/bin/env python3
"""Export a completed capture from the exact farm-built paced HawkEye diagnostic."""

import argparse
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from struct import Struct
import sys


KERNEL_RELEASE = "5.14.0-687.65.1.el9_8.x86_64"
MODULE_SHA256 = "e9a441903aa187507767437fd7883f9fffb6a933bd97a73290b7c3e4f98e9551"
FIRMWARE_SHA256 = "a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132"
BUILD_NOTE = bytes.fromhex("040000001400000003000000474e55004af4b54c47a75322388418e959e662163f91ebd2")
BUILD_ID = BUILD_NOTE[16:].hex()
BDF = "0000:02:00.0"
INSTALL = Path("/root/hawkeye-paced")
MODULE_STATE = Path("/sys/module/hawkeye_native_diag")
PCI_DEVICE = Path("/sys/bus/pci/devices") / BDF
FIRMWARE_NAME = "hawkeye-payload/paced-a96e949ecb908fab/prores-av1-6.hwp"
CAPTURE = Path("/sys/kernel/debug/hawkeye_native_diag/paced_capture.bin")
FARM_LOCK = Path("/run/lock/hawkeye-codec-bar0.lock")
CAPTURE_HEADER = Struct("<8sIIQQ")
FIRMWARE_HEADER = Struct("<8s6I6I")
FRAME_HEADER = Struct("<II4Q")
PCI_HEADER = Struct("<HHH")
PACING_FPS = 32
GROUP_PICTURES = 6


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def pinned_file(path, expected):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022
                and 0 < info.st_size <= 8 * 1024 * 1024, f"unexpected installed file {path}")
        payload = stream.read(info.st_size + 1)
    require(sha256(payload).hexdigest() == expected, f"installed asset digest differs for {path}")
    return payload


def verify_runtime(seconds):
    require(os.uname().release == KERNEL_RELEASE, "running kernel differs from the staged module")
    require((PCI_DEVICE / "driver/module").resolve(strict=True) == MODULE_STATE.resolve(strict=True),
            "the expected module is not bound to HawkEye")
    require((MODULE_STATE / "notes/.note.gnu.build-id").read_bytes() == BUILD_NOTE,
            "loaded module differs from the reviewed paced build")
    with (PCI_DEVICE / "config").open("rb", buffering=0) as config:
        prefix = config.read(PCI_HEADER.size)
    require(len(prefix) == PCI_HEADER.size, "truncated HawkEye PCI configuration")
    vendor, device, command = PCI_HEADER.unpack(prefix)
    require((vendor, device) == (0x1172, 0xA149) and not command & 7,
            "expected the HawkEye endpoint with decode and bus mastering disabled")
    params = MODULE_STATE / "parameters"
    expected = {"bdf": BDF, "paced_name": FIRMWARE_NAME, "paced_seconds": str(seconds), "result": "0"}
    for name, value in expected.items():
        require((params / name).read_text().strip() == value, f"unexpected runtime parameter {name}")


def expected_capture_bytes(firmware, seconds):
    require(seconds in range(3, 601, 3), "duration must be a multiple of three seconds from 3 through 600")
    require(len(firmware) >= FIRMWARE_HEADER.size, "truncated paced firmware header")
    magic, *sizes = FIRMWARE_HEADER.unpack_from(firmware)
    require(magic == b"HWPFX001" and FIRMWARE_HEADER.size + sum(sizes) == len(firmware),
            "invalid paced firmware header")
    count = seconds * PACING_FPS
    return CAPTURE_HEADER.size + count * FRAME_HEADER.size + count // GROUP_PICTURES * sum(sizes[GROUP_PICTURES:])


def read_capture(path, extent, seconds):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "capture must be a regular debugfs blob")
        capture = stream.read(extent + 1)
    require(len(capture) == extent, "capture length differs from the approved workload")
    magic, count, group, start_ns, drained_ns = CAPTURE_HEADER.unpack_from(capture)
    expected_duration_ns = (count - 1) * 1_000_000_000 // PACING_FPS
    require(magic == b"HWPTR001" and count == seconds * PACING_FPS and group == GROUP_PICTURES and
            start_ns > 0 and drained_ns > start_ns + expected_duration_ns, "unexpected capture header")
    return capture


def collect(seconds):
    """Called while holding the shared farm transport lock."""
    require(INSTALL.resolve(strict=True) == INSTALL, "unexpected trusted installation path")
    info = INSTALL.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o077,
            "expected a private root-owned installation directory")
    pinned_file(INSTALL / "hawkeye_native_diag.ko", MODULE_SHA256)
    firmware = pinned_file(Path("/lib/firmware") / FIRMWARE_NAME, FIRMWARE_SHA256)
    extent = expected_capture_bytes(firmware, seconds)
    verify_runtime(seconds)
    capture = read_capture(CAPTURE, extent, seconds)
    verify_runtime(seconds)
    return capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", required=True, type=int, choices=range(3, 601, 3),
                        metavar="SECONDS", help="duration of the already completed paced replay")
    args = parser.parse_args()
    require(os.geteuid() == 0 and not sys.stdout.isatty(), "use a reviewed root-owned invocation with binary output")
    fd = os.open(FARM_LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "unsafe farm operation lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        capture = collect(args.seconds)
        sys.stdout.buffer.write(capture)
        sys.stdout.buffer.flush()
        print("HAWKEYE_PACED_CAPTURE " + json.dumps({
            "bdf": BDF, "kernel_release": KERNEL_RELEASE, "module_sha256": MODULE_SHA256, "build_id": BUILD_ID,
            "firmware_sha256": FIRMWARE_SHA256, "capture_sha256": sha256(capture).hexdigest(),
            "bytes": len(capture), "seconds": args.seconds,
        }, sort_keys=True), file=sys.stderr, flush=True)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from error
