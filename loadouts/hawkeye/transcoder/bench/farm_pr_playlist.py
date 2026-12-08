#!/usr/bin/env python3
"""Replay the sealed HawkEye common-base persona and geometry switches over BAR0."""

from contextlib import redirect_stdout
import fcntl
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time


INSTALL = Path("/root/hawkeye-pr-playlist")
LOCK = "/run/lock/hawkeye-codec-bar0.lock"
SEQUENCE = ((1, 1080), (2, 1080), (1, 1080), (2, 1080), (10, 1440), (2, 1080))
CHECKS = ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width")
MAX_PARTIAL_BYTES = 16 * 1024 * 1024
MAX_OUTPUT_BYTES = 65536
MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_INPUT_BYTES_1440 = 65536


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(data):
    return sha256(data).hexdigest()


def trust(path, directory=False):
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError(f"untrusted package path {path}")
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(kind(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
            f"untrusted owner or mode for {path}")
    return path


def load_guard(path):
    spec = importlib.util.spec_from_file_location("hawkeye_pr_bar0_guard", trust(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def asset(record, size_limit):
    relative = Path(record["path"])
    require(relative.parts and not relative.is_absolute() and ".." not in relative.parts,
            f"asset path leaves the installed package: {relative}")
    path = trust(INSTALL / relative)
    require(0 < path.stat().st_size <= size_limit, f"invalid asset size for {path}")
    data = path.read_bytes()
    require(digest(data) == record["sha256"], f"the sealed asset changed: {path}")
    return path, data


def verify_assets(plan):
    require(plan["schema"] == 1 and plan["interface_version"] == 1 and
            [(item["persona"], item["height"]) for item in plan["segments"]] == list(SEQUENCE),
            "unexpected PR playlist")
    require(plan["routed_base_timing_pass"] is True and plan["routed_persona_timing_pass"] is True,
            "the base and all three partial images need routed timing sign-off")
    require(set(plan["persona_provenance"]) == {"1", "2", "10"}, "the three matched partial images are required")
    for timing in (plan["timing"], *(item["timing"] for item in plan["persona_provenance"].values())):
        slack = timing["slack_ns"]
        require(set(slack) == set(CHECKS) and all(value >= 0 for value in slack.values()),
                "the base and all partial images need all five routed timing checks")
    for key in ("guard", "host_binary"):
        asset(plan[key], 1024 * 1024)
    for index, segment in enumerate(plan["segments"]):
        require((segment["partial"] is None) == (index == 0), "only the boot segment can omit a partial image")
        if index:
            provenance = plan["persona_provenance"][str(segment["persona"])]
            require(segment["partial"]["sha256"] == provenance["partial_sha256"], "partial image differs from the routed persona")
            asset(segment["partial"], MAX_PARTIAL_BYTES)
        frames = segment["frames"]
        require(len(frames) == 6 and frames[0]["random_access"] and frames[0]["keyframe"],
                "each segment must restart with the fixed six-picture random-access fixture")
        for frame in frames:
            asset(frame["input"], MAX_INPUT_BYTES_1440 if segment["persona"] == 10 else MAX_INPUT_BYTES)
            asset(frame["output"], MAX_OUTPUT_BYTES)


def invoke(binary, bar, operation, *args, stdin=None, timeout=15):
    result = subprocess.run([binary, bar, operation, *map(str, args)], stdin=stdin, text=True, capture_output=True,
                            timeout=timeout, cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    require(result.returncode == 0 and not result.stderr,
            f"{operation} failed ({result.returncode}): {result.stderr.strip()}")
    return dict(token.split("=", 1) for token in result.stdout.split())


def drain(binary, bar, persona, generation):
    status = invoke(binary, bar, "drain-pr")
    require((int(status["persona"]), int(status["generation"])) == (persona, generation),
            "drained identity differs from the segment")
    return int(status["drained_ns"])


def switch(binary, bar, plan, segment, generation):
    _, image = asset(segment["partial"], MAX_PARTIAL_BYTES)
    fd = os.memfd_create("hawkeye-fixed-partial", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    with os.fdopen(fd, "w+b") as stream:
        stream.write(image)
        stream.flush()
        fcntl.fcntl(stream, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK |
                    fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
        stream.seek(0)
        status = invoke(binary, bar, "load-verified", plan["base_id"], plan["interface_version"], segment["persona"],
                        stdin=stream, timeout=180)
    require((int(status["persona"]), int(status["generation"]), int(status["image_bytes"])) ==
            (segment["persona"], generation, len(image)), "partial load returned the wrong identity or byte count")
    return {**status, "partial_image_sha256": segment["partial"]["sha256"]}


def replay_frame(binary, bar, persona, sequence, frame, packet, picture, length):
    arguments = [0, sequence, frame["pts"], frame["dts"], int(frame["random_access"]), packet, picture]
    if persona == 10:
        return invoke(binary, bar, "frame-av1-1440p", *arguments, length, int(frame["keyframe"]))
    return invoke(binary, bar, "frame", *arguments)


def replay(guard, plan, captured):
    path = trust(INSTALL / plan["host_binary"]["path"])
    results = []
    with guard.memory_decode() as bar:
        baseline = guard.snapshot(bar.parent)
        drain(path, bar, 1, 1)
        for index, segment in enumerate(plan["segments"]):
            persona, generation = segment["persona"], index + 1
            if index:
                switch_status = switch(path, bar, plan, segment, generation)
            else:
                require(segment["partial"] is None, "boot segment must use the already checked common SRAM")
                switch_status = None
            segment_ready = drain(path, bar, persona, generation)
            current = guard.snapshot(bar.parent)
            require(current == baseline, f"PCIe endpoint changed after loading segment {index}")
            rows = []
            output_path = captured / f"segment-{index}.obu"
            with output_path.open("xb") as output:
                for sequence, frame in enumerate(segment["frames"]):
                    limit = MAX_INPUT_BYTES_1440 if persona == 10 else MAX_INPUT_BYTES
                    packet, _ = asset(frame["input"], limit)
                    _, oracle = asset(frame["output"], MAX_OUTPUT_BYTES)
                    picture = captured / "current.obu"
                    timing = replay_frame(path, bar, persona, sequence, frame, packet, picture, len(oracle))
                    raw = picture.read_bytes()
                    require((int(timing["stream"]), int(timing["sequence"]), int(timing["generation"]),
                             int(timing["keyframe"]), int(timing["bytes"])) ==
                            (0, sequence, generation, int(frame["keyframe"]), len(oracle)) and raw == oracle,
                            f"segment {index} picture {sequence} differs from its fenced oracle")
                    rows.append({**timing, "host_complete_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                                 "sha256": digest(raw)})
                    output.write(raw)
                    picture.unlink()
            if index > 0:
                require(segment_ready > results[-1]["drained_ns"], "segment boundaries are not monotonic")
            results.append({"segment": index, "persona": persona, "generation": generation, "height": segment["height"],
                            "switch": switch_status, "ready_ns": segment_ready, "drained_ns": drain(path, bar, persona, generation),
                            "pcie_link": {key: current[key] for key in ("pci_id", "speed", "width")},
                            "frames": rows, "capture": output_path.name, "capture_sha256": digest(output_path.read_bytes())})
    record = captured / "playlist.json"
    record.write_text(json.dumps({"base_id": plan["base_id"], "sof_sha256": plan["sof_sha256"], "segments": results}, indent=2) + "\n")
    return record, [captured / segment["capture"] for segment in results]


def main():
    require(os.geteuid() == os.getegid() == 0 and not sys.argv[1:] and not sys.stdout.isatty(),
            "run the exact approved root command with binary output redirected")
    trust(INSTALL, directory=True)
    plan = json.loads(trust(INSTALL / "plan.json").read_text())
    verify_assets(plan)
    guard = load_guard(INSTALL / plan["guard"]["path"])
    output = sys.stdout.buffer
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "rb+") as lock, tempfile.TemporaryDirectory(prefix="replay-", dir=INSTALL) as scratch:
        info = os.fstat(lock.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
                "untrusted HawkEye lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        signal.alarm(1550)
        try:
            with redirect_stdout(sys.stderr):
                metadata, sections = replay(guard, plan, Path(scratch))
            with tarfile.open(mode="w|", fileobj=output) as archive:
                for file in [metadata, *sections]:
                    archive.add(file, arcname=file.name, recursive=False)
            output.flush()
            print("HAWKEYE_PHYSICAL_PR_PLAYLIST_EXACT " + json.dumps({"segments": len(SEQUENCE), "sof_sha256": plan["sof_sha256"]}),
                  file=sys.stderr, flush=True)
        finally:
            signal.alarm(0)


if __name__ == "__main__":
    def interrupted(signum, _frame):
        raise InterruptedError(f"PR replay interrupted by signal {signum}")

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(signum, interrupted)
    try:
        main()
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from error
