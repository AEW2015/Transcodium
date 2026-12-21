#!/usr/bin/env python3
"""Seal the two fixed 40 Hz farm profiles for an exact reviewed routed SOF."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import stat

import stretch40_protocol as protocol


HERE = Path(__file__).resolve().parent
WORKTREE = HERE.parents[2]
BENCH = WORKTREE / "transcoder/bench"
GUARDS = {
    BENCH / "farm_bar0_smoke.py": "2e923f63597555ee69db0b4c84878940e1d094ef4c5e8cf2cccd52d08c5a6838",
    BENCH / "native_dma/farm_payload_smoke.py": "44540dc2dd53b0efe2fc239c8781ce602798bd1905419aced79f89d8516daa9c",
}


def open_bounded(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    stream = os.fdopen(fd, "rb")
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
        stream.close()
        raise ValueError(f"invalid asset extent or type for {path}")
    return stream, info.st_size


def small_asset(path, maximum):
    stream, length = open_bounded(path, maximum)
    with stream:
        data = stream.read(length + 1)
    protocol.require(len(data) == length, f"asset changed while reading {path}")
    return data


def reviewed_artifacts(sof, timing_path):
    protocol.require(sof.suffix == ".sof", "expected a candidate Quartus .sof file")
    stream, length = open_bounded(sof, 128 * 1024 * 1024)
    with stream:
        protocol.require(stream.read(4) == b"SOF\0", "candidate does not have the Quartus SOF signature")
        stream.seek(0)
        sof_sha = file_digest(stream, "sha256").hexdigest()
        protocol.require(stream.tell() == length and os.fstat(stream.fileno()).st_size == length,
                         "SOF changed while hashing")
    fit = small_asset(sof.with_suffix(".fit.summary"), 8 * 1024 * 1024)
    sta = small_asset(sof.with_suffix(".sta.summary"), 8 * 1024 * 1024)
    timing = small_asset(timing_path, 1024 * 1024)
    permit = protocol.build_permit(sof_sha, sof.stem, fit, sta, timing)
    return permit, {"candidate.fit.summary": fit, "candidate.sta.summary": sta, "timing-receipt.json": timing}


def generate(sof, timing_path, output):
    permit, bundle = reviewed_artifacts(sof, timing_path)
    for name in ("farm_stretch40_capture.py", "stretch40_protocol.py"):
        bundle[name] = (HERE / name).read_bytes()
    for path, checksum in GUARDS.items():
        bundle[path.name] = path.read_bytes()
        protocol.require(protocol.digest(bundle[path.name]) == checksum, f"reviewed board guard changed: {path}")
    bundle["build.json"] = (json.dumps(permit, sort_keys=True) + "\n").encode()
    digests = {name: protocol.digest(data) for name, data in bundle.items()}
    firmware = {info["filename"] for info in protocol.PROFILES.values()}
    digests.update({info["filename"]: info["firmware_sha256"] for info in protocol.PROFILES.values()})
    digests["hawkeye_native_diag.ko"] = protocol.MODULE_SHA256
    template = (HERE / "install_farm_stretch40.py.in").read_text()
    for marker in ("@@DIGESTS@@", "@@PERMIT@@", "@@FIRMWARE_NAMES@@", "@@FIRMWARE_DIR@@"):
        protocol.require(template.count(marker) == 1, f"unexpected installer template binding {marker}")
    installer = template.replace("@@DIGESTS@@", repr(digests)).replace("@@PERMIT@@", repr(permit))
    installer = installer.replace("@@FIRMWARE_NAMES@@", repr(tuple(sorted(firmware))))
    installer = installer.replace("@@FIRMWARE_DIR@@", repr(protocol.FIRMWARE_DIR))
    compile(installer, "install_farm_stretch40.py", "exec")
    output.mkdir(parents=True)
    for name, data in bundle.items():
        (output / name).write_bytes(data)
    (output / "install_farm_stretch40.py").write_text(installer)
    return {**permit, "installer_sha256": protocol.digest(installer.encode()), "files_sha256": digests}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sof", type=Path)
    parser.add_argument("timing_receipt", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(generate(args.sof, args.timing_receipt, args.output), indent=2))
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
