#!/usr/bin/env python3
"""Operate the HawkEye codec BAR0 on the farm host from a trusted root bundle."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
import time


PCI_SYSFS = Path("/sys/bus/pci/devices")
ROOT_BDF, ENDPOINT_BDF = "0000:00:01.1", "0000:02:00.0"
ROOT_ID, ENDPOINT_ID = (0x8086, 0x1905), (0x1172, 0xA149)
IO, MEM, BUS_MASTER = 0x1, 0x2, 0x4
BAR0_CONFIG = 0x10
BOOT_GENERATION = "1"
CODEC_FILES = {1: ("prores", "obu"), 2: ("hevc", "obu"),
               3: ("prores", "h264"), 4: ("prores", "hevc"), 5: ("h264", "obu"),
               6: ("h264", "h264"), 7: ("h264", "hevc"), 8: ("hevc", "h264"), 9: ("hevc", "hevc"),
               10: ("hevc", "obu"), 11: ("hevc", "obu"), 12: ("h264", "obu")}


def frame_paths(bundle, persona, sequence):
    input_ext, output_ext = CODEC_FILES[persona]
    input_name = "input" if persona >= 5 else "frame"
    output_name = "expected" if persona >= 5 else "frame"
    return bundle / f"{input_name}-{sequence}.{input_ext}", bundle / f"{output_name}-{sequence}.{output_ext}"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def pci_config(device):
    with (device / "config").open("rb", buffering=0) as file:
        return struct.unpack("<HHH", file.read(6))


def bar0_config(device):
    with (device / "config").open("rb", buffering=0) as file:
        file.seek(BAR0_CONFIG)
        return struct.unpack("<I", file.read(4))[0]


def write_bar0_config(device, address):
    vendor, product, command = pci_config(device)
    require((vendor, product) == ENDPOINT_ID and not command & (IO | MEM | BUS_MASTER),
            "BAR programming requires the exact HawkEye with decode and bus mastering disabled")
    with (device / "config").open("r+b", buffering=0) as file:
        file.seek(BAR0_CONFIG)
        require(file.write(struct.pack("<I", address)) == 4, "short PCI BAR0 write")
    require(bar0_config(device) == address, "raw PCI BAR0 did not read back as written")


def topology(allow_absent=False):
    root = (PCI_SYSFS / ROOT_BDF).resolve(strict=True)
    require(pci_config(root)[:2] == ROOT_ID, "unexpected PCIe root-port identity")
    children = [child for child in root.iterdir()
                if len(child.name) == len(ENDPOINT_BDF) and child.name[4] == ":"]
    if allow_absent and not children:
        return root, None
    require(len(children) == 1 and children[0].name == ENDPOINT_BDF,
            f"unexpected functions below {ROOT_BDF}: {children}")
    device = children[0]
    require((PCI_SYSFS / ENDPOINT_BDF).resolve(strict=True) == device,
            "endpoint sysfs symlink does not match the expected root port")
    return root, device


def snapshot(device):
    vendor, product, command = pci_config(device)
    require((vendor, product) == ENDPOINT_ID, "live PCI config space is not HawkEye a149")
    require(not (device / "driver").is_symlink(), "HawkEye has a bound kernel driver")
    require(not command & (IO | BUS_MASTER), "unexpected PCI I/O decode or bus mastering")
    start, end, flags = map(lambda item: int(item, 16),
                            (device / "resource").read_text().splitlines()[0].split())
    bar = device / "resource0"
    require(start and end - start + 1 == 4096 and flags & 0x200 and bar.stat().st_size == 4096,
            "BAR0 is missing or is not the assigned 4 KiB memory BAR")
    speed = (device / "current_link_speed").read_text().strip()
    width = int((device / "current_link_width").read_text())
    require(speed.startswith("8.0 ") and width == 8, f"HawkEye link is {speed} ×{width}")
    return {"boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "bdf": device.name, "root": ROOT_BDF, "pci_id": f"{vendor:04x}:{product:04x}",
            "command": command, "enable_count": int((device / "enable").read_text()),
            "bar0_start": start, "bar0_bytes": end - start + 1, "bar0_config": bar0_config(device),
            "bar0_readable": os.access(bar, os.R_OK), "bar0_writable": os.access(bar, os.W_OK),
            "speed": speed, "width": width}


def log(name, value):
    print(name, json.dumps(value, sort_keys=True), flush=True)


def digest(path):
    sha256 = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            sha256.update(block)
    return sha256.hexdigest()


def trusted(path, directory=False):
    info = path.lstat()
    file_type = stat.S_ISDIR if directory else stat.S_ISREG
    require(file_type(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            f"expected a root-owned {'directory' if directory else 'regular file'} protected from writes: {path}")
    return path


def load_bundle(bundle, count):
    bundle = bundle.absolute()
    require(bundle == bundle.resolve(strict=True), "bundle path must not traverse a symlink")
    for directory in (*bundle.parents, bundle):
        trusted(directory, directory=True)
    manifest = json.loads(trusted(bundle / "manifest.json").read_text())
    require(manifest["schema"] == 1 and len(manifest["frames"]) >= count,
            "smoke bundle schema or frame count mismatch")
    persona = manifest.get("persona_id", 1)
    require(type(persona) is int and persona in CODEC_FILES, "smoke bundle has an unknown codec persona")
    binary = trusted(bundle / "hawkeye-bar-replay")
    require(digest(binary) == manifest["bar_replay_sha256"], "BAR replay binary hash mismatch")
    frames = manifest["frames"][:count]
    for sequence, frame in enumerate(frames):
        packet, expected = map(trusted, frame_paths(bundle, persona, sequence))
        require(packet.stat().st_size == frame["input_bytes"] and digest(packet) == frame["input_sha256"],
                f"input packet mismatch for sequence {sequence}")
        require(expected.stat().st_size == frame["output_bytes"] and digest(expected) == frame["output_sha256"],
                f"output oracle mismatch for sequence {sequence}")
    return bundle, binary, persona, frames


def invoke(binary, *arguments):
    result = subprocess.run([binary, *map(str, arguments)], text=True, capture_output=True,
                            timeout=240, cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    if result.stderr:
        print(result.stderr, end="", flush=True)
    print(result.stdout, end="", flush=True)
    require(result.returncode == 0, f"BAR replay exited {result.returncode}")
    return dict(field.split("=", 1) for field in result.stdout.split())


def restore_decode(device, before, enabled_here):
    original = before["command"]
    vendor, product, command = pci_config(device)
    require((vendor, product) == ENDPOINT_ID, "endpoint identity changed during smoke")
    if enabled_here:
        (device / "enable").write_text("0\n")
        _, _, command = pci_config(device)
    if command != original:
        require(command ^ original == MEM, f"unrelated PCI command flags changed: {command:#06x}")
        with (device / "config").open("r+b", buffering=0) as file:
            file.seek(4)
            require(file.write(struct.pack("<H", original)) == 2, "short PCI command restore")
    live_bar = bar0_config(device)
    if live_bar != before["bar0_config"]:
        require(before["bar0_config"] == 0 and live_bar == before["bar0_start"],
                f"unexpected BAR0 during restore: {live_bar:#010x}")
        write_bar0_config(device, before["bar0_config"])
    after = snapshot(device)
    require(after == before, "restored endpoint differs from preflight")
    log("HARDWARE_RESTORED", after)


@contextmanager
def memory_decode():
    _, device = topology()
    before = snapshot(device)
    log("HARDWARE_BEFORE", before)
    assigned = before["bar0_start"]
    raw_bar = before["bar0_config"]
    require(0 < assigned < 1 << 32 and assigned % 4096 == 0 and raw_bar in (0, assigned),
            f"unexpected MMIO BAR0 allocation {raw_bar:#010x} for {assigned:#010x}")
    if not raw_bar:
        require(before["command"] == 0 and before["enable_count"] == 0,
                "an unassigned raw BAR0 must be idle before temporary setup")
    enabled_here = False
    try:
        if not raw_bar:
            write_bar0_config(device, assigned)
            log("BAR0_CONFIG_TEMPORARY", {"address": assigned})
        if not before["enable_count"]:
            (device / "enable").write_text("1\n")
            enabled_here = True
        live = snapshot(device)
        require(live["command"] == (before["command"] | MEM) and live["bar0_config"] == assigned,
                "PCI memory space failed to enable at the existing BAR0 allocation")
        yield device / "resource0"
    finally:
        restore_decode(device, before, enabled_here)


def codec_info(binary, bar_path, persona):
    info = invoke(binary, bar_path, "info")
    require(info.get("generation") == BOOT_GENERATION and info.get("persona") == str(persona),
            f"expected freshly configured persona {persona}, observed {info}")
    return info


def smoke(bundle, count, stream):
    bundle, binary, persona, frames = load_bundle(bundle, count)
    if count == 0:
        with memory_decode() as bar_path:
            info = codec_info(binary, bar_path, persona)
        log("HAWKEYE_BAR0_INFO_PASS", info)
        return
    with memory_decode() as bar_path:
        codec_info(binary, bar_path, persona)
        path = Path(tempfile.mkdtemp(prefix="capture-", dir=bundle))
        print(f"CAPTURE_DIRECTORY {path}", flush=True)
        for index, frame in enumerate(frames):
            pts = frame["pts"]
            packet, oracle = frame_paths(bundle, persona, index)
            capture = path / oracle.name
            random_access = int(bool(frame.get("random_access", index == 0)))
            result = invoke(binary, bar_path, "frame", stream, index, pts, frame.get("dts", pts), random_access,
                            packet, capture)
            require((result.get("stream"), result.get("sequence"), result.get("generation")) ==
                    (str(stream), str(index), BOOT_GENERATION), f"unexpected frame identity for sequence {index}")
            if "keyframe" in frame or index == 0:
                require(result.get("keyframe") == str(int(bool(frame.get("keyframe", True)))),
                        f"unexpected keyframe flag at sequence {index}")
            require(int(result["bytes"]) == capture.stat().st_size == frame["output_bytes"]
                    and digest(capture) == frame["output_sha256"], f"byte mismatch for sequence {index}")
            log("FRAME_EXACT", {"sequence": index, "sha256": frame["output_sha256"],
                                "bytes": frame["output_bytes"]})
    log("HAWKEYE_BAR0_SMOKE_PASS", {"stream": stream, "pictures": count, "capture": str(path)})


def rescan():
    root, device = topology(allow_absent=True)
    require(device is None, "endpoint already exists; leave it in place")
    (root / "pci_bus/0000:02/rescan").write_text("1\n")
    for _ in range(20):
        _, device = topology(allow_absent=True)
        if device is not None:
            log("HAWKEYE_RESCAN", snapshot(device))
            return
        time.sleep(0.25)
    raise RuntimeError("HawkEye did not enumerate through its fixed subordinate bus")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("preflight", help="read farm PCIe state without opening BAR0")
    commands.add_parser("rescan", help="scan only the verified HawkEye bus if its endpoint is absent")
    info = commands.add_parser("info", help="check fitted codec BAR signatures and persona")
    info.add_argument("bundle", type=Path)
    info.set_defaults(count=0, stream=0)
    replay = commands.add_parser("smoke", help="run exact compressed codec BAR transactions")
    replay.add_argument("bundle", type=Path)
    replay.add_argument("--count", type=int, choices=range(1, 16), default=1)
    replay.add_argument("--stream", type=int, choices=(0, 1), default=0)
    args = parser.parse_args()
    if args.action == "preflight":
        _, device = topology()
        log("HAWKEYE_PREFLIGHT", snapshot(device))
        return
    require(os.geteuid() == 0, f"{args.action} requires explicit root invocation on farm")
    lock_path = "/run/lock/hawkeye-codec-bar0.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "r+b") as lock:
        lock_info = os.fstat(lock.fileno())
        require(stat.S_ISREG(lock_info.st_mode) and lock_info.st_uid == 0 and not lock_info.st_mode & 0o022,
                f"unsafe farm lock file: {lock_path}")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "rescan":
            rescan()
        else:
            smoke(args.bundle, args.count, args.stream)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from error
