"""Synchronous jobs over a single, short-lived Linux file descriptor."""
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Optional

from . import _media, clips
from .device import MAX_OUTPUT, SLOTS, Stream, status, _device_error
from .errors import HawkEyeError, require
from .progress import _Timer, _cpu


@dataclass(frozen=True)
class Result:
    output: Optional[str]
    frames: int
    source_seconds: float
    first_sequence: int
    next_sequence: int
    encode_fps: float
    preflight_seconds: float
    pcie_encode_seconds: float
    mux_verify_seconds: float
    total_seconds: float
    host_cpu_seconds: float
    mp4_sha256: Optional[str]


def _capture(device, plan, stream, sink, total, timer):
    received = sent = stamp = 0
    pending = None
    timer.encode_start = monotonic()
    timer.report("encode", 0, total)
    last = monotonic()
    while received < total:
        advanced = False
        if sent < total and sent - received < SLOTS:
            if pending is None:
                pending = plan.packet(stream, sent % plan.clip.frames)
            try:
                device.queue(device.first + sent, pending)
            except BlockingIOError:
                pass
            except OSError as exc:
                raise _device_error(exc) from exc
            else:
                pending = None
                sent += 1
                advanced = True
        if received < sent:
            try:
                data, timestamp = device.take(device.first + received)
            except BlockingIOError:
                pass
            except OSError as exc:
                raise _device_error(exc) from exc
            else:
                i = received % plan.clip.frames
                require(timestamp > stamp, "ledger", "Completion time went backwards. Contact the operator.")
                require(sha256(data).hexdigest() == plan.outputs[i % len(plan.outputs)], "mismatch",
                        f"Output frame {received+1} failed verification. Stop and contact the operator.")
                if sink is not None:
                    sink.write(data)
                stamp = timestamp
                received += 1
                timer.report("encode", received, total)
                advanced = True
        if advanced:
            last = monotonic()
        else:
            require(monotonic() - last < 3, "timeout", "HawkEye stopped responding. Check status.")
            sleep(0.00005)
    timer.report("close", total, total)


def _publish(plan, elementary, output, stream):
    candidate = elementary.with_name("candidate.mp4")
    ref = plan.reference
    require(clips.digest(elementary) == ref["annex_b_sha256"], "mismatch", "Video verification failed.")
    tools = clips.APP / "tools"
    offsets = _media.mux(tools/"ffmpeg", tools/"ffprobe", elementary, Path(plan.clip.path),
                         candidate, plan.index)
    digest = clips.digest(candidate)
    plan.unchanged(stream)
    require(offsets == ref["audio_offsets"] and digest == ref["output_sha256"], "mismatch",
            "Final output or audio verification failed. Contact the operator.")
    os.link(candidate, output)
    return digest


def _run(source, output, repeat, progress):
    timer = _Timer(progress)
    try:
        if output is not None:
            require(output.suffix.lower() == ".mp4" and output.parent.is_dir(),
                    "output", "Choose an MP4 file in an existing folder.")
            require(not os.path.lexists(output), "exists", "Choose another output name. File already exists.")
        status().check(repeat*clips.LOAD_FRAMES if output is None else 0)
        timer.report("check")
        plan = clips._prepare(source, load_only=output is None, reading=timer.reading)
        count = repeat * plan.clip.frames
        if output is not None:
            _media.ensure_disk_space(output.parent, count, MAX_OUTPUT)
        stage = TemporaryDirectory(prefix=".hawkeye-", dir=output.parent) if output else nullcontext()
        with stage as folder, Path(plan.clip.path).open("rb") as stream:
            plan.unchanged(stream)
            elementary = Path(folder)/"video.hevc" if folder else None
            started = monotonic()
            with (elementary.open("xb") if elementary else nullcontext()) as sink, Stream(count) as device:
                _capture(device, plan, stream, sink, count, timer)
            closed = monotonic()
            plan.unchanged(stream)
            digest = None
            if output:
                timer.report("verify", count, count)
                digest = _publish(plan, elementary, output, stream)
        finished = monotonic()
        elapsed = closed - started
        return Result(str(output) if output else None, count, repeat * plan.clip.duration_seconds,
                      device.first, device.first+count, count/max(elapsed, 1e-9), started-timer.start,
                      elapsed, finished-closed, finished-timer.start, _cpu()-timer.cpu, digest)
    except FileExistsError as exc:
        raise HawkEyeError("exists", "The output name was taken. Choose a new name.") from exc
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise HawkEyeError("file", f"File processing failed. {str(exc)[:180]}") from exc


def encode(source, output, *, progress=None):
    """Encode one approved MOV, release the device and publish a verified MP4."""
    return _run(source, Path(output).expanduser(), 1, progress)


def load(repeat=1, *, source="load", progress=None):
    """Run consecutive ten-minute workloads. Check each output frame and discard it."""
    require(type(repeat) is int and 1 <= repeat <= 6, "capacity", "Choose 1 to 6 ten-minute passes.")
    return _run(source, None, repeat, progress)
