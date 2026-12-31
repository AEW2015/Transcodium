"""Common progress contract for preflight, encode and publication."""
from dataclasses import dataclass
import resource
from time import monotonic, process_time
from typing import Optional

from .errors import Cancelled


@dataclass(frozen=True)
class Progress:
    stage: str
    completed: int
    total: int
    elapsed_seconds: float
    host_cpu_seconds: float
    encode_fps: float
    eta_seconds: Optional[float]
    input_fraction: Optional[float] = None

    @property
    def fraction(self):
        if self.stage == "check":
            return self.input_fraction or 0.0
        return self.completed / self.total if self.total else 0.0

    def __str__(self):
        if self.stage == "check":
            state = "Reading metadata" if self.input_fraction is None else f"{self.fraction:.0%} checked"
            return f"Input · {state} | {self.elapsed_seconds:.1f}s elapsed | host {self.host_cpu_seconds:.1f} CPU-s"
        label = {"encode": "FPGA", "verify": "Checking MP4", "close": "Closing device"}[self.stage]
        filled = int(20 * self.fraction)
        eta = f" | ~{self.eta_seconds:.0f}s left" if self.eta_seconds is not None else ""
        return (f"{label} [{'#'*filled}{'-'*(20-filled)}] {self.completed:,}/{self.total:,} "
                f"| {self.encode_fps:.1f} fps | host {self.host_cpu_seconds:.1f} CPU-s{eta}")


def _cpu():
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    return process_time() + child.ru_utime + child.ru_stime


class _Timer:
    def __init__(self, progress):
        self.callback = progress
        self.start = monotonic()
        self.cpu = _cpu()
        self.last = self.encode_start = 0
        self.fps = 0.0

    def reading(self, done, total):
        if self.callback is None:
            return
        now = monotonic()
        if done < total and now - self.last < 0.15:
            return
        self.last = now
        event = Progress("check", 0, 0, now-self.start, _cpu()-self.cpu, 0.0, None, min(1.0, done/total))
        if self.callback(event) is False:
            raise Cancelled()

    def report(self, stage, done=0, total=0):
        now = monotonic()
        if stage == "encode" and done:
            self.fps = done / max(now - self.encode_start, 1e-9)
            if done != total and now - self.last < 0.15:
                return
        if self.callback is None:
            return
        self.last = now
        eta = (total - done) / self.fps if stage == "encode" and self.fps and done < total else None
        if self.callback(Progress(stage, done, total, now-self.start, _cpu()-self.cpu, self.fps, eta)) is False:
            raise Cancelled()
