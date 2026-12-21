#!/usr/bin/env python3
"""Run one pinned HawkEye native duplex profile and stream only its exact capture."""

from contextlib import redirect_stdout
import fcntl
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


INSTALL = Path("/root/hawkeye-paced-duplex")
KERNEL_RELEASE = "5.14.0-687.65.1.el9_8.x86_64"
MODULE_SHA256 = "91c3c3f659ccd02e7d2002ab5643588e42ddcc47a7fb880abf7abc22bed062ca"
FIRMWARE_SHA256 = "a96e949ecb908fabd52425cb6e715846e1e667cf0c1604da81784593854f3132"
FIRMWARE_NAME = "hawkeye-payload/paced-a96e949ecb908fab/prores-av1-6.hwp"
BDF = "0000:02:00.0"
MODULE_BUILD_ID = "bddbfbe0d922a03f8f80f9282843674f0bb834cb"
BUILD_NOTE_HEADER = bytes.fromhex("040000001400000003000000474e5500")
PASS_MARKER = "HAWKEYE_NATIVE_PACED_DUPLEX_PASS"
FINISH = re.compile(r"HAWKEYE_NATIVE_FINISH result=(-?\d+) quarantined=(\d+)$")
PASS = re.compile(PASS_MARKER + r" sequence_count=(\d+) capture_bytes=(\d+)$")
INSPECT_PREFIXES = (PASS_MARKER, "HAWKEYE_NATIVE_FINISH", "HAWKEYE_NATIVE_BEGIN", "HAWKEYE_NATIVE_QUARANTINE")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(data):
    return sha256(data).hexdigest()


def load_installed(name):
    path = INSTALL / (name + ".py")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
            f"unsafe installed helper {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_install_directory():
    info = INSTALL.lstat()
    require(INSTALL.resolve(strict=True) == INSTALL and stat.S_ISDIR(info.st_mode) and
            info.st_uid == info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o700,
            "expected a private root-owned duplex installation")


def checked_permit(paced):
    def read_record(name):
        path = INSTALL / name
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and
                not info.st_mode & 0o022 and 0 < info.st_size <= 1024 * 1024,
                f"unsafe installed record {path}")
        return path.read_bytes()

    permit = json.loads(read_record("build.json"))
    timing = read_record("timing-receipt.json")
    timing_summary = json.loads(timing)
    require(os.uname().release == KERNEL_RELEASE == permit["kernel_release"] and
            permit["module_sha256"] == MODULE_SHA256 and permit["firmware_sha256"] == FIRMWARE_SHA256 and
            permit["routed_timing_pass"] is True and
            re.fullmatch("[0-9a-f]{64}", permit["sof_sha256"]) and
            permit["routed_timing_receipt_sha256"] == digest(timing) and
            timing_summary["sof_sha256"] == permit["sof_sha256"] and
            timing_summary["routed_timing_pass"] is True and
            permit["module_build_id"] == MODULE_BUILD_ID, "invalid duplex build permit")
    paced.pinned_file(INSTALL / "hawkeye_native_diag.ko", MODULE_SHA256)
    firmware = paced.pinned_file(Path("/lib/firmware") / FIRMWARE_NAME, FIRMWARE_SHA256)
    return permit, firmware


class StderrBoard:
    def __init__(self, board):
        self.board = board
        self.retained = False

    def __getattr__(self, name):
        return getattr(self.board, name)

    def log(self, marker, data):
        if marker == "HAWKEYE_PAYLOAD_RETAINED":
            self.retained = True
        with redirect_stdout(sys.stderr):
            self.board.log(marker, data)


def transcript_outcome(records, bdf, extent, seconds, *, release_count=None):
    begin, finish, passed = [], [], []
    quarantined = touched = False
    for number, record in enumerate(records):
        message = record.splitlines()[0]
        if not any(marker in message for marker in INSPECT_PREFIXES):
            continue
        touched = True
        if bdf not in record:
            quarantined = True
            continue
        quarantined |= "HAWKEYE_NATIVE_QUARANTINE" in message
        if "HAWKEYE_NATIVE_BEGIN" in message:
            begin.append(number)
        if "HAWKEYE_NATIVE_FINISH" in message:
            match = FINISH.search(message)
            if not match:
                quarantined = True
                continue
            finish.append((number, int(match[1]), int(match[2])))
        if PASS_MARKER in message:
            match = PASS.search(message)
            if not match:
                quarantined = True
                continue
            passed.append((number, int(match[1]), int(match[2])))
    safe = (not quarantined and len(finish) == 1 and finish[0][2] == 0 and
            len(begin) <= 1 and (not begin or begin[0] < finish[0][0]))
    count = seconds * 32 if release_count is None else release_count
    exact = (safe and len(begin) == len(passed) == 1 and begin[0] < passed[0][0] < finish[0][0] and
             finish[0][1] == 0 and passed[0][1:] == (count, extent))
    return touched, safe, exact


def transport_markers(log):
    markers = {"HAWKEYE_FARM_PAYLOAD_SAFE": [], "HAWKEYE_FARM_PACED_DUPLEX_PASS": []}
    lines = log.splitlines()
    for index, line in enumerate(lines):
        marker, _, value = line.partition(" ")
        if marker in markers:
            markers[marker].append((index, json.loads(value)))
    return lines, markers["HAWKEYE_FARM_PAYLOAD_SAFE"], markers["HAWKEYE_FARM_PACED_DUPLEX_PASS"]


def classify_transport(log, returncode, sof_sha256):
    """Classify the farm stage independently of slower capture verification."""
    if returncode not in (0, 1) or any(marker in log for marker in
                                       ("HAWKEYE_PAYLOAD_RETAINED", "HAWKEYE_NATIVE_QUARANTINE")):
        return "payload_hold"
    try:
        _, safe, passed = transport_markers(log)
        if len(safe) != 1 or safe[0][1] != {"bdf": BDF, "sof_sha256": sof_sha256}:
            return "payload_hold"
        if returncode == 1 and not passed:
            return "payload_fail_safe"
        if (returncode == 0 and len(passed) == 1 and safe[0][0] < passed[0][0] and
                passed[0][1]["bdf"] == BDF and passed[0][1]["sof_sha256"] == sof_sha256):
            return "payload_pass"
    except (KeyError, TypeError, ValueError):
        pass
    return "payload_hold"


def running_build(paced, permit):
    return (paced.MODULE_STATE / "notes/.note.gnu.build-id").read_bytes() == (
        BUILD_NOTE_HEADER + bytes.fromhex(permit["module_build_id"]))


def collect_bound(paced, permit, extent, seconds):
    paced.FIRMWARE_NAME = FIRMWARE_NAME
    paced.BUILD_NOTE = BUILD_NOTE_HEADER + bytes.fromhex(permit["module_build_id"])

    def check_runtime():
        paced.verify_runtime(seconds)
        require((paced.MODULE_STATE / "parameters/paced_duplex").read_text().strip() == "Y",
                "loaded module did not enable duplex pacing")

    check_runtime()
    data = paced.read_capture(paced.CAPTURE, extent, seconds)
    check_runtime()
    return data


def verify_read_request_size(device, minimum):
    with (device / "config").open("rb", buffering=0) as config_file:
        config = config_file.read(256)
    require(len(config) == 256 and config[6] & 0x10, "the PCIe capability list is unavailable")
    offset = config[0x34] & 0xFC
    visited = set()
    while 0x40 <= offset <= 0xFC and offset not in visited:
        visited.add(offset)
        if config[offset] == 0x10:
            require(offset + 10 <= len(config), "the PCIe device control register is unavailable")
            control = int.from_bytes(config[offset + 8:offset + 10], "little")
            encoded_size = (control >> 12) & 7
            require(encoded_size <= 5, "the PCIe maximum read request size is reserved")
            actual = 128 << encoded_size
            require(actual >= minimum, f"PCIe maximum read request size is {actual} bytes, needs {minimum}")
            return actual
        offset = config[offset + 1] & 0xFC
    raise RuntimeError("the PCIe capability list has no device control register")


def run(board, payload, paced, permit, firmware, seconds):
    identity = {"bdf": BDF, "sof_sha256": permit["sof_sha256"]}
    if payload.MODULE_STATE.exists():
        board.log("HAWKEYE_PAYLOAD_RETAINED", identity)
        raise RuntimeError("a native diagnostic module is already present")
    _, device = board.topology()
    if "minimum_configured_read_request_bytes" in permit:
        verify_read_request_size(device, permit["minimum_configured_read_request_bytes"])
    before = board.snapshot(device)
    require(before["command"] == before["enable_count"] == 0 and
            before["bar0_config"] in (0, before["bar0_start"]) and
            0 < before["bar0_start"] < 1 << 32 and before["bar0_start"] % 4096 == 0,
            "HawkEye must be the exact disabled idle endpoint with assigned 4 KiB BAR0")
    command = ["/usr/sbin/insmod", str(INSTALL / "hawkeye_native_diag.ko"), f"bdf={BDF}",
               f"paced_name={FIRMWARE_NAME}", f"paced_seconds={seconds}", "paced_duplex=1"]
    extent = paced.expected_capture_bytes(firmware, seconds)
    insertion_complete, safe_unload = True, False
    payload.PREFIXES = INSPECT_PREFIXES
    with os.fdopen(os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC),
                   "rb", buffering=0) as kernel:
        try:
            os.lseek(kernel.fileno(), 0, os.SEEK_END)
            payload.verify_bar(board)
            if before["bar0_config"] == 0:
                board.write_bar0_config(device, before["bar0_start"])
            insertion_complete = False
            proc = subprocess.run(command, check=False, stdout=subprocess.DEVNULL, timeout=seconds + 90, cwd="/")
            with redirect_stdout(sys.stderr):
                records = payload.kernel_receipt(kernel.fileno())
            touched, safe, exact = transcript_outcome(records, BDF, extent, seconds,
                                                      release_count=permit.get("release_count"))
            module_present = payload.MODULE_STATE.exists()
            safe_unload = safe and module_present and running_build(paced, permit)
            rejected_before_probe = proc.returncode > 0 and not module_present and not touched
            insertion_complete = proc.returncode >= 0 and (safe_unload or rejected_before_probe)
            require(proc.returncode == 0, f"module insertion exited {proc.returncode}")
            require(safe_unload and exact, "missing exact, non-quarantined duplex terminal transcript")
            data = collect_bound(paced, permit, extent, seconds)
        finally:
            try:
                payload.finish_transport(board, device, before, identity, insertion_complete, safe_unload)
            except BaseException:
                if not board.retained:
                    board.log("HAWKEYE_PAYLOAD_RETAINED", identity)
                raise
    return data


def main():
    require(os.geteuid() == 0 and sys.argv[1:] in (["--seconds", "3"], ["--seconds", "600"]) and
            not sys.stdout.isatty(), "use the installed root command for exactly three or 600 seconds")
    seconds = int(sys.argv[2])
    # Keep fd 1 reserved for the archived binary. Even a child's output now goes to stderr.
    with os.fdopen(os.dup(1), "wb") as binary:
        os.dup2(2, 1)
        check_install_directory()
        payload = load_installed("farm_payload_smoke")
        pace = load_installed("farm_paced_capture")
        board = StderrBoard(load_installed("farm_bar0_smoke"))
        permit, firmware = checked_permit(pace)
        lock = os.open(pace.FARM_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(lock)
            require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
                    "unsafe farm operation lock")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data = run(board, payload, pace, permit, firmware, seconds)
            binary.write(data)
            binary.flush()
            board.log("HAWKEYE_FARM_PACED_DUPLEX_PASS", {
                **permit, "bdf": BDF, "seconds": seconds, "bytes": len(data), "capture_sha256": digest(data),
            })
        finally:
            os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(str(error)) from error
