"""Approved media and immutable reference manifests for the local beta."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import subprocess

from . import _media
from .progress import _Timer
from .errors import HawkEyeError, require

APP = Path("/opt/hawkeye-t111-fixed")
LOAD = Path.home() / "hawkeye-trial111-notebooks/trial111-load-10min.mov"
LOAD_FRAMES = 18000
SAMPLES = {
    "camera": ("camera135", "ad5eb29d2c0234fc70963fc87818e0fb29a64e4565d4f683fda78898add3aad4"),
    "bunny": ("bunny900", "6904cbd04773280ed4b598387a4756f7b0964b3cff40a5901969080961c9488d"),
    "minute": ("minute1800", "41728c3e3306bc2c461cf49935acc14867595c1558cadfbe6fbde761a4e6c5ae"),
}
TOOLS = {
    "ffmpeg": "ae3219bf5cfccab6203b025516e34ea62c5c43a1f9f3caecf253d97fa774b803",
    "ffprobe": "4d00751f66f15d5fcc9edc59a841cd5a764e04d1d8de78c2b80c4ebaab661c84",
}


@dataclass(frozen=True)
class Clip:
    path: str
    name: str
    frames: int
    fps: float
    duration_seconds: float
    audio_tracks: int
    load_only: bool


@dataclass(frozen=True)
class _Plan:
    clip: Clip
    index: _media.Clip
    identity: tuple
    inputs: tuple
    outputs: tuple
    reference: dict

    def packet(self, stream, i):
        data = _media.load_packet(stream, self.index.packets[i])
        require(sha256(data).hexdigest() == self.inputs[i % len(self.inputs)], "input",
                f"Frame {i + 1} differs from the approved clip. Use the original sample.")
        return data

    def unchanged(self, stream):
        require(self.identity == _identity(os.fstat(stream.fileno())) ==
                _identity(Path(self.clip.path).stat()), "input", "Input changed during verification.")


def _identity(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def sample(name):
    """Return a local MOV path for camera, bunny, minute or load."""
    if name == "load":
        return LOAD
    require(name in SAMPLES, "input", "Choose camera, bunny, minute or load.")
    return APP / (SAMPLES[name][0] + ".mov")


def digest(path, reading=None):
    checksum = sha256()
    total = path.stat().st_size if reading else 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
            if total:
                reading(stream.tell(), total)
    return checksum.hexdigest()


def _asset(path, expected):
    try:
        for item in (path, *path.parents):
            st = item.lstat()
            require(not stat.S_ISLNK(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022,
                    "runtime", f"Unprotected runtime file {item.name}. Contact the operator.")
        require(path.is_file() and digest(path) == expected, "runtime",
                f"Unexpected {path.name} version. Contact the operator.")
    except OSError as exc:
        raise HawkEyeError("runtime", f"Missing or unreadable {path.name}. Use the prepared Linux host.") from exc
    return path


def _references():
    return {name: json.loads(_asset(APP / (profile+"-reference.json"), checksum).read_bytes())
            for name, (profile, checksum) in SAMPLES.items()}


def _prepare(source, load_only=False, reading=None):
    try:
        if isinstance(source, str) and source in (*SAMPLES, "load"):
            source = sample(source)
        path = Path(source).expanduser().resolve(strict=True)
        require(path.is_file() and path.suffix.lower() == ".mov", "input",
                "Choose an approved MOV file or a sample name.")
        before = _identity(path.stat())
        refs = _references()
        probe = _asset(APP / "tools/ffprobe", TOOLS["ffprobe"])
        if load_only:
            name, ref = "load", {}
            inputs = tuple(h for r in refs.values() for h in r["input_hashes"])
            outputs = tuple(h for r in refs.values() for h in r["annex_b_hashes"])
            count = LOAD_FRAMES
        else:
            require(path != LOAD, "input", "Use load() for the ten-minute workload.")
            _asset(APP / "tools/ffmpeg", TOOLS["ffmpeg"])
            fingerprint = digest(path, reading)
            name = next((k for k, r in refs.items() if r["source_sha256"] == fingerprint), None)
            require(name is not None, "input", "Use the original camera, bunny or minute MOV for this beta.")
            ref = refs[name]
            inputs, outputs = tuple(ref["input_hashes"]), tuple(ref["annex_b_hashes"])
            count = ref["picture_count"]
        index = _media.inspect(path, probe)
        require(len(index.packets) == count and len(inputs) == len(outputs) > 0 and
                ((load_only and index.rate == 30 and not index.audio) or
                 (not load_only and len(inputs) == count)), "input", "Unexpected sample layout or duration.")
        clip = Clip(str(path), name, count, float(index.rate), float(count/index.rate),
                    len(index.audio), load_only)
        plan = _Plan(clip, index, before, inputs, outputs, ref)
        with path.open("rb") as stream:
            if load_only:
                for i in range(count):
                    plan.packet(stream, i)
                    if reading:
                        reading(i+1, count)
            plan.unchanged(stream)
        return plan
    except (OSError, ValueError, KeyError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        raise HawkEyeError("input", f"Could not verify the input clip. {str(exc)[:180]}") from exc


def check(source="camera", *, load_only=False, progress=None):
    """Validate a sample, installed tools and reference data without opening the card."""
    timer = _Timer(progress)
    timer.report("check")
    return _prepare(source, load_only or source == "load" or Path(source).expanduser() == LOAD,
                    timer.reading).clip
