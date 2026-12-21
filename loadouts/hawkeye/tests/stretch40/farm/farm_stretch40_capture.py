#!/usr/bin/env python3
"""Run the installed 40 Hz HawkEye profile and emit the verified retired capture."""

from contextlib import redirect_stdout
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
from struct import Struct
import subprocess
import sys
import time


INSTALL = Path("/root/hawkeye-paced-stretch40")
FARM_LOCK = Path("/run/lock/hawkeye-codec-bar0.lock")
FIRMWARE_ROOT = Path("/lib/firmware")
MODULE_STATE = Path("/sys/module/hawkeye_native_diag")
PCI_DEVICE = Path("/sys/bus/pci/devices/0000:02:00.0")
CAPTURE = Path("/sys/kernel/debug/hawkeye_native_diag/paced_capture.bin")
PCI_HEADER = Struct("<HHH")
KERNEL_PASS = "HAWKEYE_NATIVE_PACED_DUPLEX_PASS"
PASS_MARKER = "HAWKEYE_FARM_PACED_STRETCH40_PASS"
SAFE_MARKER = "HAWKEYE_FARM_PAYLOAD_SAFE"
RETAINED = "HAWKEYE_PAYLOAD_RETAINED"
KERNEL_QUARANTINE = "HAWKEYE_NATIVE_QUARANTINE"
INSPECT_PREFIXES = (KERNEL_PASS, "HAWKEYE_NATIVE_FINISH", "HAWKEYE_NATIVE_BEGIN", KERNEL_QUARANTINE)
FINISH = re.compile(r"HAWKEYE_NATIVE_FINISH result=(-?\d+) quarantined=(\d+)$")
PASS = re.compile(KERNEL_PASS + r" sequence_count=(\d+) capture_bytes=(\d+)$")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}


def trusted_install():
    info = INSTALL.lstat()
    if (INSTALL.resolve(strict=True) != INSTALL or not stat.S_ISDIR(info.st_mode) or
            info.st_uid != 0 or info.st_gid != 0 or stat.S_IMODE(info.st_mode) != 0o700):
        raise RuntimeError("expected a private root-owned 40 Hz installation")


def load_installed(name):
    path = INSTALL / (name + ".py")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o022:
        raise RuntimeError(f"unsafe installed helper {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    # Python -I excludes the script directory. Only import reviewed root files.
    trusted_install()
    protocol = load_installed("stretch40_protocol")
else:
    import stretch40_protocol as protocol


def read_installed(path, maximum, expected=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        protocol.require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and
                         not info.st_mode & 0o022 and 0 < info.st_size <= maximum, f"unsafe installed file {path}")
        data = stream.read(info.st_size + 1)
    protocol.require(len(data) == info.st_size and (expected is None or expected == protocol.digest(data)),
                     f"installed file changed or digest differs for {path}")
    return data


def firmware_path(profile):
    base = FIRMWARE_ROOT.resolve(strict=True)
    path = base / protocol.firmware_name(profile)
    for directory in path.parents:
        info = directory.lstat()
        protocol.require(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0 and
                         not info.st_mode & 0o022, f"unsafe firmware path directory {directory}")
    return path


def checked_permit(profile):
    protocol.require(os.uname().release == protocol.KERNEL_RELEASE, "the live kernel differs from the fixed module build")
    permit = json.loads(read_installed(INSTALL / "build.json", 1024 * 1024))
    reviewed = read_installed(INSTALL / "timing-receipt.json", 1024 * 1024)
    fit = read_installed(INSTALL / "candidate.fit.summary", 8 * 1024 * 1024)
    sta = read_installed(INSTALL / "candidate.sta.summary", 8 * 1024 * 1024)
    protocol.require(permit == protocol.build_permit(permit["sof_sha256"], permit["revision"], fit, sta, reviewed),
                     "invalid installed 40 Hz permit")
    read_installed(INSTALL / "hawkeye_native_diag.ko", 8 * 1024 * 1024, protocol.MODULE_SHA256)
    selected = protocol.PROFILES[profile]
    firmware = read_installed(firmware_path(profile), selected["firmware_bytes"],
                              selected["firmware_sha256"])
    return permit, protocol.firmware_assets(firmware, profile)


class StderrBoard:
    def __init__(self, board):
        self.board = board
        self.retained = False

    def __getattr__(self, name):
        return getattr(self.board, name)

    def log(self, marker, data):
        if marker == RETAINED:
            self.retained = True
        with redirect_stdout(sys.stderr):
            self.board.log(marker, data)


def transcript_outcome(records, profile):
    begin, finish, passed = [], [], []
    unsafe = touched = False
    for number, record in enumerate(records):
        line = record.splitlines()[0]
        if not any(marker in line for marker in INSPECT_PREFIXES):
            continue
        touched = True
        device = re.search(rf"(?:^|[;\s])hawkeye_native_diag {re.escape(protocol.BDF)}: (.*)$", line)
        if not device:
            unsafe = True
            continue
        message = device[1]
        if message.startswith("HAWKEYE_NATIVE_BEGIN "):
            begin.append(number)
        elif match := FINISH.fullmatch(message):
            finish.append((number, int(match[1]), int(match[2])))
        elif match := PASS.fullmatch(message):
            passed.append((number, int(match[1]), int(match[2])))
        else:
            unsafe = True
    safe = (not unsafe and len(finish) == 1 and finish[0][2] == 0 and
            len(begin) <= 1 and (not begin or begin[0] < finish[0][0]))
    exact = (safe and len(begin) == len(passed) == 1 and begin[0] < passed[0][0] < finish[0][0] and
             finish[0][1] == 0 and passed[0][1:] == (protocol.PICTURES, protocol.PROFILES[profile]["capture_bytes"]))
    return touched, safe, exact


def matching_records(log):
    safe, passed = [], []
    lines = log.splitlines()
    for index, line in enumerate(lines):
        marker, _, value = line.partition(" ")
        if marker == SAFE_MARKER:
            safe.append((index, json.loads(value)))
        elif marker == PASS_MARKER:
            passed.append((index, json.loads(value)))
    return lines, safe, passed


def classify_transport(log, returncode, sof_sha256, *, profile):
    """Return the existing SRAM campaign decision from 40 Hz stderr and status."""
    if (not protocol.is_digest(sof_sha256) or returncode not in (0, 1) or
            any(marker in log for marker in (RETAINED, KERNEL_QUARANTINE))):
        return "payload_hold"
    try:
        lines, safe, passed = matching_records(log)
        if len(safe) != 1 or safe[0][1] != {"bdf": protocol.BDF, "sof_sha256": sof_sha256}:
            return "payload_hold"
        if returncode == 1 and not passed:
            return "payload_fail_safe"
        if returncode != 0 or len(passed) != 1 or safe[0][0] >= passed[0][0]:
            return "payload_hold"
        receipt = passed[0][1]
        named = protocol.profile_identity(receipt, profile)
        bound = {**named, "capture_sha256": receipt["capture_sha256"], "start_ns": receipt["start_ns"],
                 "drained_ns": receipt["drained_ns"]}
        if (receipt != bound or named["sof_sha256"] != sof_sha256 or receipt["routed_timing_pass"] is not True or
                not all(protocol.is_digest(receipt[key]) for key in ("capture_sha256", "routed_timing_receipt_sha256",
                                                                  "fit_summary_sha256", "sta_summary_sha256")) or
                not protocol.capture_window_valid(bound["start_ns"], bound["drained_ns"])):
            return "payload_hold"
        if transcript_outcome(lines[:safe[0][0]], profile)[2]:
            return "payload_pass"
    except (KeyError, TypeError, ValueError):
        pass
    return "payload_hold"


def running_build():
    return (MODULE_STATE / "notes/.note.gnu.build-id").read_bytes() == protocol.BUILD_NOTE


def verify_runtime(profile):
    protocol.require((PCI_DEVICE / "driver/module").resolve(strict=True) == MODULE_STATE.resolve(strict=True),
                     "the fixed module did not bind the HawkEye endpoint")
    protocol.require(running_build(), "loaded GNU Build ID differs from the reviewed module")
    with (PCI_DEVICE / "config").open("rb", buffering=0) as config:
        prefix = config.read(PCI_HEADER.size)
    protocol.require(len(prefix) == PCI_HEADER.size, "truncated HawkEye PCI command")
    vendor, device, command = PCI_HEADER.unpack(prefix)
    protocol.require((vendor, device, command & 7) == (0x1172, 0xa149, 0),
                     "expected HawkEye BAR decoding and bus mastering disabled after DMA")
    detail = "Y" if protocol.PROFILES[profile]["high_detail"] else "N"
    expected = {"bdf": protocol.BDF, "paced_name": protocol.firmware_name(profile), "paced_seconds": "600",
                "paced_duplex": "Y", "paced_stretch40": "Y", "paced_high_detail": detail, "result": "0"}
    for name, value in expected.items():
        protocol.require((MODULE_STATE / "parameters" / name).read_text().strip() == value,
                         f"unexpected live module parameter {name}")


def collect(profile, assets, insertion_window):
    verify_runtime(profile)
    extent = protocol.PROFILES[profile]["capture_bytes"]
    fd = os.open(CAPTURE, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        protocol.require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "capture must be a regular debugfs blob")
        data = stream.read(extent + 1)
    start, drained = protocol.validate_capture(data, assets, profile, insertion_window)
    verify_runtime(profile)
    return data, start, drained


def run(board, payload, permit, profile, assets):
    identity = {"bdf": protocol.BDF, "sof_sha256": permit["sof_sha256"]}
    if payload.MODULE_STATE.exists():
        board.log(RETAINED, identity)
        raise RuntimeError("a native diagnostic module is already present")
    _, device = board.topology()
    before = board.snapshot(device)
    protocol.require(before["command"] == before["enable_count"] == 0 and
                     before["bar0_config"] in (0, before["bar0_start"]) and
                     0 < before["bar0_start"] < 1 << 32 and before["bar0_start"] % 4096 == 0,
                     "HawkEye must be the disabled idle endpoint with assigned 4 KiB BAR0")
    detail = int(protocol.PROFILES[profile]["high_detail"])
    command = ["/usr/sbin/insmod", str(INSTALL / "hawkeye_native_diag.ko"), f"bdf={protocol.BDF}",
               f"paced_name={protocol.firmware_name(profile)}", "paced_seconds=600", "paced_duplex=1",
               "paced_stretch40=1", f"paced_high_detail={detail}"]
    insertion_complete, safe_unload = True, False
    payload.PREFIXES = INSPECT_PREFIXES
    with os.fdopen(os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC), "rb", buffering=0) as kernel:
        try:
            os.lseek(kernel.fileno(), 0, os.SEEK_END)
            payload.verify_bar(board)
            if before["bar0_config"] == 0:
                board.write_bar0_config(device, before["bar0_start"])
            insertion_complete = False
            started = time.monotonic_ns()
            proc = subprocess.run(command, check=False, stdout=subprocess.DEVNULL,
                                  timeout=protocol.SECONDS + 90, cwd="/", env=ENV)
            stopped = time.monotonic_ns()
            with redirect_stdout(sys.stderr):
                records = payload.kernel_receipt(kernel.fileno())
            touched, safe, exact = transcript_outcome(records, profile)
            module_present = payload.MODULE_STATE.exists()
            safe_unload = safe and module_present and running_build()
            rejected_before_probe = proc.returncode > 0 and not module_present and not touched
            insertion_complete = proc.returncode >= 0 and (safe_unload or rejected_before_probe)
            protocol.require(proc.returncode == 0, f"module insertion exited {proc.returncode}")
            protocol.require(safe_unload and exact, "missing exact, non-quarantined 40 Hz terminal transcript")
            data = collect(profile, assets, (started, stopped))
        finally:
            try:
                payload.finish_transport(board, device, before, identity, insertion_complete, safe_unload)
            except BaseException:
                if not board.retained:
                    board.log(RETAINED, identity)
                raise
    return data


def main():
    allowed = (["--fixture", "held-out"], ["--fixture", "high-detail"])
    protocol.require(os.geteuid() == 0 and sys.argv[1:] in allowed and not sys.stdout.isatty(),
                     "use the installed root command for one of the two fixed 40 Hz fixtures")
    profile = sys.argv[2]
    with os.fdopen(os.dup(1), "wb") as binary:
        os.dup2(2, 1)
        trusted_install()
        payload = load_installed("farm_payload_smoke")
        board = StderrBoard(load_installed("farm_bar0_smoke"))
        permit, assets = checked_permit(profile)
        lock = os.open(FARM_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(lock)
            protocol.require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
                             "unsafe shared HawkEye operation lock")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            data, start, drained = run(board, payload, permit, profile, assets)
            binary.write(data)
            binary.flush()
            board.log(PASS_MARKER, {**protocol.profile_identity(permit, profile), "capture_sha256": protocol.digest(data),
                                    "start_ns": start, "drained_ns": drained})
        finally:
            os.close(lock)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit(str(error)) from error
