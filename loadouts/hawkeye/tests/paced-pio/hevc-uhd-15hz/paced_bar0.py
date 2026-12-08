#!/usr/bin/env python3
"""Run the fixed native UHD HEVC to AV1 stream-0 PIO diagnostic."""
import argparse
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


INSTALL = Path("/root/hawkeye-hevc-uhd-pio15")
LOCK = "/run/lock/hawkeye-codec-bar0.lock"
MANIFEST_SHA = "79c1fb809e00107c3ab160765c20bfe6a5645864c54fac2dc8b5b55ae7682cb9"
GUARD_SHA = "2e923f63597555ee69db0b4c84878940e1d094ef4c5e8cf2cccd52d08c5a6838"
FPS, GROUP, PERSONA = 15, 24, 11
GENERATION = 1
PERIOD_NS = 1_000_000_000 // FPS
SECONDS = (8,)
BOUNDARIES = ("upload_started_ns", "uploaded_ns", "submit_started_ns", "submitted_ns",
              "fenced_ns", "fetch_started_ns", "fetched_ns", "host_complete_ns")
sleep = time.sleep


def now_ns():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def load_guard():
    root = Path(__file__).absolute().parent
    require(root == INSTALL and root.resolve(strict=True) == root, "wrong fixed package path")
    for parent in (*root.parents, root):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                f"untrusted parent directory {parent}")
    path = root / "farm_bar0_smoke.py"
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022 and
            sha256(path.read_bytes()).hexdigest() == GUARD_SHA, "untrusted guarded BAR0 helper")
    spec = importlib.util.spec_from_file_location("farm_bar0_smoke", path)
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    return guard


def load_assets(guard):
    fixture_dir = guard.trusted(INSTALL / "fixture", directory=True)
    manifest_path = guard.trusted(fixture_dir / "manifest.json")
    require(guard.digest(manifest_path) == MANIFEST_SHA, "fixture manifest changed")
    manifest = json.loads(manifest_path.read_text())
    require(manifest["schema"] == 1 and manifest["persona_id"] == PERSONA and
            manifest["output_size"] == [3840, 2160] and len(manifest["frames"]) == GROUP and
            manifest["closed_gops"] == 8, "unexpected pacing fixture profile")
    platform = json.loads(guard.trusted(INSTALL / "host-build.json").read_text())
    build_pins = guard.trusted(INSTALL / "source-pins.json")
    require(guard.digest(build_pins) == platform["source_pins_sha256"], "source pins changed after host preparation")
    pins = json.loads(build_pins.read_text())
    binary = guard.trusted(INSTALL / "hawkeye-bar-replay")
    require(guard.digest(binary) == platform["bar_replay_sha256"] and
            pins["files"]["hawkeye_bar_replay.c"] == platform["host_c_sha256"],
            "the host binary differs from the sealed build")
    assets = []
    source_run = sha256()
    for i, entry in enumerate(manifest["frames"]):
        packet, expected = (guard.trusted(path) for path in guard.frame_paths(fixture_dir, PERSONA, i))
        require(entry["random_access"] == entry["keyframe"] == (i % 3 == 0), "unexpected closed GOP boundaries")
        require(0 < packet.stat().st_size == entry["input_bytes"] <= 8 * 1024 * 1024 and
                guard.digest(packet) == entry["input_sha256"], f"input changed at fixture picture {i}")
        data = expected.read_bytes()
        require(0 < len(data) == entry["output_bytes"] <= 65536 and
                sha256(data).hexdigest() == entry["output_sha256"], f"oracle changed at fixture picture {i}")
        source_run.update(data)
        assets.append((packet, data))
    require(source_run.hexdigest() == manifest["capture_sha256"], "complete fixture oracle hash changed")
    return manifest, assets, binary, pins


def invoke(binary, *arguments):
    result = subprocess.run([binary, *map(str, arguments)], text=True, capture_output=True,
                            timeout=20, cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    require(result.returncode == 0, f"BAR replay {arguments[1]} exited {result.returncode}: {result.stderr.strip()}")
    require(not result.stderr, "BAR replay emitted an unexpected error")
    return dict(field.split("=", 1) for field in result.stdout.split())


def drain(binary, bar):
    report = invoke(binary, bar, "drain-paced")
    require((report.get("persona"), report.get("generation")) == (str(PERSONA), str(GENERATION)) and
            (int(report["stream_state"]) & 0x155) == 0x101,
            "drain readback did not confirm the ready, debt-free stream")
    return int(report["drained_ns"]), int(report["stream_state"])


def wait_release(deadline):
    while (remaining := deadline - now_ns()) > 0:
        sleep(remaining / 1_000_000_000)


def write_json_line(file, value):
    file.write(json.dumps(value, separators=(",", ":")) + "\n")


def paced(guard, seconds):
    require(seconds in SECONDS, "expected a fixed pacing duration")
    count = seconds * FPS
    require(count % GROUP == 0, "schedule cannot repeat entire fixture groups")
    manifest, assets, binary, pins = load_assets(guard)
    output = Path(tempfile.mkdtemp(prefix=f"uhd-pio15-{seconds}s-", dir=INSTALL))
    packet_capture = output / "current.obu"
    rows = output / "picture-rows.jsonl.part"
    capture = output / "capture.obu.part"
    guard.log("HAWKEYE_PACED_BAR0_DIRECTORY", {"path": str(output)})
    with guard.memory_decode() as bar:
        guard.codec_info(binary, bar, PERSONA)
        initial_drain, _ = drain(binary, bar)
        start_ns = now_ns() + PERIOD_NS
        require(initial_drain < start_ns, "initial drain clock differs from scheduling clock")
        previous_done = initial_drain
        capture_hash = sha256()
        with rows.open("x") as trace, capture.open("xb") as video:
            for seq in range(count):
                i = seq % GROUP
                entry = manifest["frames"][i]
                packet, oracle = assets[i]
                release = start_ns + seq * 1_000_000_000 // FPS
                wait_release(release)
                result = invoke(binary, bar, "frame-paced", seq, int(entry["random_access"]), packet,
                                packet_capture, entry["output_bytes"], int(entry["keyframe"]))
                require((result.get("stream"), result.get("sequence"), result.get("generation"),
                         result.get("keyframe"), result.get("bytes")) ==
                        ("0", str(seq), str(GENERATION), str(int(entry["keyframe"])), str(entry["output_bytes"])),
                        f"fenced identity differs at picture {seq}")
                stamps = {key: int(result[key]) for key in BOUNDARIES}
                begin, *_, done = stamps.values()
                require(begin >= max(release, previous_done) and done > previous_done and
                        list(stamps.values()) == sorted(stamps.values()) and done <= now_ns(),
                        f"invalid CLOCK_MONOTONIC stage order at picture {seq}")
                actual = packet_capture.read_bytes()
                require(actual == oracle, f"AV1 differs from oracle at picture {seq}")
                packet_capture.unlink()
                video.write(actual)
                capture_hash.update(actual)
                write_json_line(trace, {"sequence": seq, "fixture_index": i, "pts": seq, "dts": seq,
                    "random_access": entry["random_access"], "keyframe": entry["keyframe"],
                    "input_bytes": entry["input_bytes"], "input_sha256": entry["input_sha256"],
                    "output_bytes": len(actual), "output_sha256": sha256(actual).hexdigest(),
                    "scheduled_release_ns": release, **stamps})
                previous_done = done
        drained_ns, drained_state = drain(binary, bar)
        require(previous_done <= drained_ns <= now_ns(), "end-of-run drain timestamp differs from scheduler clock")
    header = {"scheduled_fps": FPS, "output_size": [3840, 2160], "persona_id": PERSONA, "generation": GENERATION,
              "release_clock": "CLOCK_MONOTONIC", "start_ns": start_ns, "drained_ns": drained_ns,
              "outstanding_at_drain": 0, "drain_stream_state": drained_state, "transport": "pcie-pio",
              "routed_timing_pass": False, "fixture_group_pictures": GROUP, "duration_seconds": seconds,
              "capture_sha256": capture_hash.hexdigest(), "fixture_manifest_sha256": MANIFEST_SHA,
              "expected_programmed_base_id": pins["expected_programmed_base_id"],
              "image_identity_source": "expected image from external programming receipt; BAR reads persona and generation"}
    trace_path = output / "trace.jsonl.part"
    with rows.open("r") as records, trace_path.open("x") as trace:
        write_json_line(trace, header)
        for line in records:
            trace.write(line)
    capture.rename(output / "capture.obu")
    trace_path.rename(output / "trace.jsonl")
    rows.unlink()
    guard.log("HAWKEYE_PACED_BAR0_PASS", {"pictures": count, "stream": 0, "path": str(output), **header})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--seconds", required=True, type=int, choices=SECONDS)
    args = parser.parse_args()
    require(os.geteuid() == 0, "paced BAR0 requires an explicitly reviewed root invocation")
    guard = load_guard()
    capture = sys.stdout.buffer
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        info = os.fstat(lock.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022, "unsafe BAR0 lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        signal.alarm(args.seconds + 90)
        try:
            with redirect_stdout(sys.stderr):
                output = paced(guard, args.seconds)
            with tarfile.open(mode="w|", fileobj=capture) as archive:
                for name in ("trace.jsonl", "capture.obu"):
                    archive.add(output / name, arcname=name, recursive=False)
            capture.flush()
        finally:
            signal.alarm(0)


if __name__ == "__main__":
    def interrupted(signum, _frame):
        raise InterruptedError(f"paced BAR0 interrupted by signal {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    signal.signal(signal.SIGALRM, interrupted)
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from error
