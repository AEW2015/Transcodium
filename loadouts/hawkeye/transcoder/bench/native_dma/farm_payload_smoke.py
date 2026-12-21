#!/usr/bin/env python3
"""Run the installed, pinned HawkEye coherent-DMA smoke on farm."""

import fcntl
import importlib.util
import json
import mmap
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys


INSTALL = Path("/root/hawkeye-payload")
MODULE_STATE = Path("/sys/module/hawkeye_native_diag")
FIRMWARE = Path("/lib/firmware/hawkeye-payload/1b7a6042dd915b73")
ARTIFACTS = {
    INSTALL / "hawkeye_native_diag.ko": "81bb20db1e6dd2c8bfd3afba44869ab40191600e413947f1d2b670d112b3e682",
    FIRMWARE / "fixture.prores": "1b7a6042dd915b73772bbce2edba96109d86e62f62cc657025481eeea8dca4d6",
    FIRMWARE / "oracle.obu": "da0887c85858a6d8e0c2e5f9b43ad3fcc57838d0b29ca1c05b046b9a2f18538f",
}
PREFIXES = ("HAWKEYE_NATIVE_BEGIN", "HAWKEYE_CODEC_PAYLOAD_PASS", "HAWKEYE_NATIVE_FINISH",
            "HAWKEYE_NATIVE_QUARANTINE")


def guard(condition, message):
    if not condition:
        raise RuntimeError(message)


def trusted(path):
    info = path.lstat()
    guard(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_gid == 0 and
          not info.st_mode & 0o022, f"unsafe installed artifact: {path}")
    return path


def load_board():
    path = trusted(INSTALL / "farm_bar0_smoke.py")
    spec = importlib.util.spec_from_file_location("hawkeye_board_guard", path)
    board = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(board)
    return board


def checked_install(board):
    base = INSTALL.stat()
    guard(INSTALL.resolve() == INSTALL and base.st_uid == 0 and (base.st_mode & 0o777) == 0o700,
          "unsafe installation directory")
    for path, expected in ARTIFACTS.items():
        guard(board.digest(trusted(path)) == expected, f"installed digest mismatch: {path}")
    authorization = json.loads(trusted(INSTALL / "build.json").read_text())
    value = authorization["sof_sha256"]
    guard(len(value) == 64 and all(char in "0123456789abcdef" for char in value),
          "missing approved programming-image digest")
    guard(os.uname().release == authorization["kernel_release"],
          "running kernel differs from the reviewed module build")
    board.log("HAWKEYE_EXPECTED_PROGRAMMED_IMAGE", authorization)
    return authorization


def verify_bar(board):
    registers = {0x000: 0x48454e44, 0x400: 0x48444331, 0x408: 1, 0x458: 0x003fff80,
                 0x480: 0x48444332, 0x488: 1, 0x800: 0x48434d31}
    with board.memory_decode() as path:
        child = os.fork()
        if child == 0:
            # A faulting MMIO access may signal SIGBUS. The parent owns PCI restore.
            try:
                with path.open("rb", buffering=0) as resource:
                    with mmap.mmap(resource.fileno(), 4096, access=mmap.ACCESS_READ) as window:
                        actual = {register: struct.unpack_from("<I", window, register)[0] for register in registers}
                board.log("HAWKEYE_PAYLOAD_BAR_IDS", {hex(reg): hex(value) for reg, value in actual.items()})
                os._exit(0 if actual == registers else 1)
            except OSError:
                os._exit(2)
        _, status = os.waitpid(child, 0)
        guard(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0,
              "running image failed the reviewed HawkEye payload BAR identities")


def kernel_receipt(fd):
    lines = []
    while True:
        try:
            record = os.read(fd, 4096).decode("utf-8", errors="replace").strip()
        except BlockingIOError:
            break
        if not record:
            break
        if any(prefix in record for prefix in PREFIXES):
            lines.append(record)
            print(record, flush=True)
    return lines


def finish_transport(board, device, before, identity, insertion_complete, safe_unload):
    if insertion_complete and safe_unload and MODULE_STATE.exists():
        try:
            subprocess.run(["/usr/sbin/rmmod", "hawkeye_native_diag"], check=True, timeout=10, cwd="/")
        except (OSError, subprocess.SubprocessError):
            board.log("HAWKEYE_PAYLOAD_RETAINED", identity)
            raise
    if not insertion_complete or MODULE_STATE.exists():
        board.log("HAWKEYE_PAYLOAD_RETAINED", identity)
        raise RuntimeError("Native DMA state requires a coordinated farm recovery")
    board.restore_decode(device, before, False)
    board.log("HAWKEYE_FARM_PAYLOAD_SAFE", identity)


def run(board, permit):
    guard(not MODULE_STATE.exists(), "diagnostic module is already present")
    _, device = board.topology()
    before = board.snapshot(device)
    guard(before["command"] == 0 and before["enable_count"] == 0 and
          before["bar0_config"] in (0, before["bar0_start"]), "HawkEye must be disabled and idle")
    guard(0 < before["bar0_start"] < 1 << 32 and before["bar0_start"] % 4096 == 0,
          "invalid assigned 32-bit HawkEye BAR")
    verify_bar(board)
    relative = FIRMWARE.relative_to("/lib/firmware")
    command = ["/usr/sbin/insmod", str(INSTALL / "hawkeye_native_diag.ko"),
               "bdf=0000:02:00.0", f"fixture_name={relative}/fixture.prores",
               f"oracle_name={relative}/oracle.obu"]
    identity = {"bdf": board.ENDPOINT_BDF, "sof_sha256": permit["sof_sha256"]}
    insertion_complete = True
    safe_unload = False
    with os.fdopen(os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC), "rb", buffering=0) as kernel:
        try:
            os.lseek(kernel.fileno(), 0, os.SEEK_END)
            if before["bar0_config"] == 0:
                board.write_bar0_config(device, before["bar0_start"])
            insertion_complete = False
            proc = subprocess.run(command, check=False, timeout=45, cwd="/")
            insertion_complete = proc.returncode >= 0
            transcript = kernel_receipt(kernel.fileno())
            terminal = [line for line in transcript if "HAWKEYE_NATIVE_FINISH" in line]
            quarantined = any("HAWKEYE_NATIVE_QUARANTINE" in line for line in transcript)
            # A device-scoped /dev/kmsg record can append SUBSYSTEM and DEVICE lines.
            safe_unload = (len(terminal) == 1 and terminal[0].splitlines()[0].endswith("quarantined=0")
                           and not quarantined)
            result = int((MODULE_STATE / "parameters/result").read_text()) if safe_unload else -1
            guard(proc.returncode == 0, f"module insertion exited {proc.returncode}")
            guard(result == 0 and sum("HAWKEYE_CODEC_PAYLOAD_PASS" in line for line in transcript) == 1,
                  f"payload diagnostic failed or retained quarantine, result={result}")
        finally:
            finish_transport(board, device, before, identity, insertion_complete, safe_unload)
    board.log("HAWKEYE_FARM_PAYLOAD_PASS", identity)


def main():
    guard(os.geteuid() == 0 and len(sys.argv) == 1, "use the installed root command without arguments")
    board = load_board()
    permit = checked_install(board)
    lock = os.open("/run/lock/hawkeye-codec-bar0.lock",
                   os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(lock)
        guard(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
              "unsafe farm HawkEye operation lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(board, permit)
    finally:
        os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(str(error)) from error
