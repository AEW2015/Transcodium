"""Run a bounded SCU200 soak and publish verified live preview frames."""
import argparse
from collections import deque
from contextlib import ExitStack
import csv
import hashlib
import json
import mmap
import os
from pathlib import Path
import queue
import signal
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture import Codec, validate_input

FRAME_COUNT = 135
H264_HEADERS = (bytes.fromhex("b84a0d00"), bytes.fromhex("b8228340"))
NANOSECONDS = 1_000_000_000


def atomic_write(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def read_references(codec, path, checksum):
    source = path / ("reference.obu" if codec == "av1" else f"capture.{codec}")
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
            raise ValueError(f"Golden stream checksum failed for {source}")
        stream.seek(0)
        if codec == "av1":
            manifests = json.loads((path / "frames.json").read_text())
            if len(manifests) != FRAME_COUNT:
                raise ValueError("Expected 135 AV1 reference pictures")
            records = []
            for number, item in enumerate(manifests):
                size = item["av1_bytes"]
                payload = stream.read(size)
                if (item["frame"] != number or len(payload) != size or
                        hashlib.sha256(payload).hexdigest() != item["av1_sha256"] or
                        bool(item["keyframe"]) != (number == 0)):
                    raise ValueError(f"Invalid AV1 reference at frame {number}")
                records.append((size, (hashlib.sha256(payload).digest(),), number == 0))
        else:
            with (path / "packets.csv").open(newline="") as receipt:
                rows = list(csv.DictReader(receipt))
            if len(rows) != FRAME_COUNT:
                raise ValueError("Expected 135 PCM reference pictures")
            records = []
            for number, item in enumerate(rows):
                size = int(item["output_bytes"])
                payload = stream.read(size)
                if int(item["source_index"]) != number or len(payload) != size:
                    raise ValueError(f"Invalid PCM reference at frame {number}")
                digests = (hashlib.sha256(payload).digest(),)
                if codec == "h264":
                    # The loop has an odd length. Adjacent IDRs must alternate
                    # pic_id across loop boundaries as well as within a loop.
                    if payload[27:31] != H264_HEADERS[number % 2] or payload[31] <= 3:
                        raise ValueError("H.264 fixture requires a stable byte-aligned PCM header")
                    digests = tuple(hashlib.sha256(payload[:27] + idr + payload[31:]).digest()
                                    for idr in H264_HEADERS)
                records.append((size, digests, True))
        if stream.read(1):
            raise ValueError(f"Trailing data in golden stream {source}")
    return records


class Preview:
    """Display sampled JPEGs without blocking the DMA poll loop."""

    def __init__(self, codec, out, capture_cpu):
        self.out = out
        self.codec = codec
        self.queue = queue.Queue(maxsize=32 if codec == "av1" else 16)
        self.stopping = threading.Event()
        self.error = None
        self.pictures = 0
        self.name = f"scu200-soak-preview-{os.getpid()}"
        # The runner pins this process to the capture CPU. Use other CPUs
        # allowed by the enclosing cgroup for the preview when available.
        available = online_cpus() - {capture_cpu}
        cpus = sorted(available)[:2] or [capture_cpu]
        self.log = (out / "preview.log").open("wb")
        input_args = (["-f", "ivf", "-c:v", "libdav1d"] if codec == "av1"
                      else ["-f", codec])
        filters = [r"select=not(mod(n\,3))"]
        if codec == "av1":
            filters.append("crop=1920:1080:0:0")
        filters.append("scale=640:360")
        try:
            self.process = subprocess.Popen(
                ["docker", "run", "--rm", "-i", "--name", self.name, "--network", "none",
                 "--memory", "768m", "--memory-swap", "768m", "--cpus", "2",
                 "--cpuset-cpus", ",".join(map(str, cpus)), "--entrypoint", "ffmpeg",
                 "scu200-fpga:2026.2", "-nostdin", "-loglevel", "error", "-xerror",
                 "-threads", "1", "-probesize", "32", "-analyzeduration", "0",
                 *input_args, "-i", "pipe:0", "-filter_threads", "1", "-vf", ",".join(filters),
                 "-fps_mode", "passthrough", "-an", "-c:v", "mjpeg", "-threads", "1",
                 "-q:v", "4", "-flush_packets", "1", "-f", "image2pipe", "pipe:1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            )
        except OSError:
            self.log.close()
            raise
        self.writer = threading.Thread(target=self.write, daemon=True)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.writer.start()
        self.reader.start()

    def offer(self, tag, payload):
        if self.error or self.stopping.is_set():
            return
        try:
            self.queue.put_nowait((tag, payload))
        except queue.Full:
            # Dropping an inter frame can invalidate every dependent frame.
            self.error = "Preview fell behind. Frame verification is continuing."
            self.stopping.set()

    def write(self):
        try:
            with self.process.stdin as sink:
                if self.codec == "av1":
                    sink.write(struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"AV01",
                                           1920, 1088, 30, 1, 0, 0))
                while not self.stopping.is_set() or not self.queue.empty():
                    try:
                        tag, payload = self.queue.get(timeout=0.15)
                    except queue.Empty:
                        continue
                    if self.codec == "av1":
                        sink.write(struct.pack("<IQ", len(payload), tag))
                    sink.write(payload)
                    sink.flush()
        except OSError as error:
            self.error = f"Preview input closed: {error}"

    def read(self):
        pending = bytearray()
        try:
            while chunk := self.process.stdout.read1(65536):
                pending.extend(chunk)
                while (tail := pending.find(b"\xff\xd9")) >= 0:
                    image = bytes(pending[:tail + 2])
                    del pending[:tail + 2]
                    if not image.startswith(b"\xff\xd8"):
                        raise ValueError("Decoder returned an invalid JPEG")
                    atomic_write(self.out / "preview.jpg", image)
                    self.pictures += 1
                if len(pending) > 4 * 1024 * 1024:
                    raise ValueError("Preview JPEG exceeded four MiB")
        except (OSError, ValueError) as error:
            self.error = str(error)

    def close(self):
        self.stopping.set()
        try:
            if self.process.wait(timeout=8):
                self.error = self.error or "Preview decoder exited with an error. See preview.log."
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "stop", "--timeout", "2", self.name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=False, timeout=8)
            self.process.wait(timeout=4)
        finally:
            self.writer.join(timeout=1)
            self.reader.join(timeout=1)
            self.log.close()


def online_cpus():
    parent = Path("/sys/fs/cgroup/cpuset.cpus.effective")
    cpu_list = parent if parent.is_file() else Path("/sys/devices/system/cpu/online")
    cpus = set()
    for part in cpu_list.read_text().strip().split(","):
        first, _, last = part.partition("-")
        cpus.update(range(int(first), int(last or first) + 1))
    return cpus


def capture_soak(codec, data, units, references, preview, out, duration, stop):
    paced = preview.codec == "av1"
    pending, recent = deque(), deque()
    next_tag = verified = total_bytes = late = 0
    peak = peak_submit = 0.0
    started = last_progress = completed = time.monotonic_ns()
    end = started + duration * NANOSECONDS
    last_update = 0

    def publish(now, state):
        interval = recent[-1] - recent[0] if len(recent) > 1 else 0
        status = dict(state=state, codec=preview.codec, seconds=duration,
                      elapsed_s=round((now - started) / NANOSECONDS, 3),
                      frames_submitted=next_tag, frames_verified=verified,
                      bytes=total_bytes, queue_depth=codec.queue_depth,
                      offered_fps=30 if paced else None,
                      fps_recent=round((len(recent) - 1) * NANOSECONDS / interval, 2) if interval else None,
                      fps_overall=round(verified * NANOSECONDS / (completed - started), 3)
                      if completed > started else None,
                      peak_submit_to_reap_ms=round(peak_submit, 3),
                      peak_release_to_reap_ms=round(peak, 3) if paced else None,
                      missed_100ms=late if paced else None,
                      preview_frames=preview.pictures, preview_error=preview.error)
        atomic_write(out / "status.json", (json.dumps(status, indent=2) + "\n").encode())

    with (out / "frames.csv").open("w", newline="", buffering=1) as stream:
        rows = csv.writer(stream)
        rows.writerow(("tag", "source_frame", "completion_ms", "submit_to_reap_ms",
                       "release_to_reap_ms", "bytes", "pcie_cycles"))
        while True:
            now = time.monotonic_ns()
            stopping = now >= end or stop()
            if stopping and not pending:
                break
            release = started + next_tag * NANOSECONDS // 30 if paced else 0
            index = next_tag % len(units)
            epoch_boundary = paced and next_tag and index == 0
            if not stopping and now >= release and len(pending) < codec.queue_depth:
                if not epoch_boundary or not pending:
                    if epoch_boundary:
                        codec.reset()
                        last_progress = time.monotonic_ns()
                    unit = units[index]
                    offset, size = unit["offset"], unit["size"]
                    submitted = codec.enqueue(data[offset:offset + size], next_tag, next_tag)
                    if submitted is not None:
                        pending.append((next_tag, submitted[0], release))
                        next_tag += 1
                        last_progress = time.monotonic_ns()
                        continue
                    if epoch_boundary:
                        raise RuntimeError("The AV1 queue was busy immediately after reset")
            if pending and (result := codec.reap()) is not None:
                tag, submitted, released = pending.popleft()
                _, completed, job, payload = result
                size, digests, keyframe = references[tag % len(units)]
                digest = digests[tag % len(digests)]
                if (job.status & 7 != 2 or job.error_code or job.output_bytes != size or
                        job.result_tag != tag or job.result_pts != tag or bool(job.flags & 1) != keyframe or
                        len(payload) != size or hashlib.sha256(payload).digest() != digest):
                    raise RuntimeError(f"Frame {tag} failed byte or completion verification")
                verified += 1
                total_bytes += size
                submit_ms = (completed - submitted) / 1e6
                peak_submit = max(peak_submit, submit_ms)
                age = (completed - released) / 1e6 if paced else None
                if paced:
                    peak = max(peak, age)
                    late += age > 100
                recent.append(completed)
                while recent[0] < completed - 3 * NANOSECONDS:
                    recent.popleft()
                rows.writerow((tag, tag % len(units), round((completed - started) / 1e6, 3),
                               round(submit_ms, 3), round(age, 3) if paced else "", size, job.cycles))
                preview.offer(tag, payload)
                last_progress = completed
            if now - last_update >= 250_000_000:
                publish(now, "Draining" if stopping else "Capturing")
                last_update = now
            if (pending or not stopping and now >= release) and now - last_progress > 3 * NANOSECONDS:
                raise TimeoutError("SCU200 queue stopped completing work")
            time.sleep(0.0002)
    if not verified and not stop():
        raise RuntimeError("No verified pictures")
    publish(time.monotonic_ns(), "Stopped" if stop() else "Soak complete")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", choices=("h264", "hevc", "av1"))
    parser.add_argument("out", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("duration", type=int, choices=range(1, 301), metavar="SECONDS")
    parser.add_argument("capture_cpu", type=int)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    refs = read_references(args.codec, args.reference, args.sha256)
    manifest_path = args.input / f"{'h264' if args.codec == 'av1' else args.codec}.json"
    manifest = json.loads(manifest_path.read_text())
    cancelled = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: cancelled.set())
    signal.signal(signal.SIGINT, lambda *_: cancelled.set())

    def stop():
        return cancelled.is_set() or (args.out / "stop").exists()

    with ExitStack() as stack:
        source = stack.enter_context((args.input / "input.icpf").open("rb"))
        data = stack.enter_context(mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ))
        units = validate_input(manifest, data, 4 * 1024 * 1024)
        if len(units) != len(refs):
            raise ValueError("Source and golden stream picture counts differ")
        if args.check:
            print(f"Verified playlist and reference for {args.codec}, {len(units)} pictures")
            return
        if stop():
            return
        fd = os.open("/dev/scu200-codec-0000:01:00.0", os.O_RDWR | os.O_CLOEXEC)
        stack.callback(os.close, fd)
        codec = Codec(fd)
        fourcc = b"p4a1" if args.codec == "av1" else b"icpf"
        if codec.queue_depth != 2 or codec.input_format != int.from_bytes(fourcc, "little"):
            raise RuntimeError("Unexpected SCU200 image or queue ABI")
        if max(unit["size"] for unit in units) > codec.input_capacity:
            raise ValueError("Input picture exceeds the active image capacity")
        if max(ref[0] for ref in refs) > codec.capacity:
            raise ValueError("Golden picture exceeds the output capacity")
        codec.reset()
        preview = Preview(args.codec, args.out, args.capture_cpu)
        stack.callback(preview.close)
        capture_soak(codec, data, units, refs, preview, args.out, args.duration, stop)


if __name__ == "__main__":
    main()
