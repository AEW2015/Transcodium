"""Feed YUYV frames to the dual-encoder LPDDR5 image over the queued PCIe ABI."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import math
from pathlib import Path
import sys
import time

CAMERA = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(CAMERA / 'host'), str(CAMERA.parents[1] / 'host')]
from cam8 import MAX_RESULT_BYTES, MIN_RESULT_BYTES, RAW_BYTES
from capture import Codec

INPUT_FORMAT = int.from_bytes(b'yuy8', 'little')
INPUT_BYTES = 1920 * 1080 * 2
EOF = object()
READING = object()


def _check_image(codec):
    if (codec.signature, codec.queue_depth, codec.input_format,
            codec.input_capacity, codec.capacity) != (
                0x53435003, 2, INPUT_FORMAT, INPUT_BYTES, MAX_RESULT_BYTES):
        raise RuntimeError('Expected the SCU200 yuy8 LPDDR5 image with two YUYV/CPR8 slots. '
                           f'Found format {codec.input_format:#x}, depth {codec.queue_depth}, '
                           f'input {codec.input_capacity}, output {codec.capacity}')


def _run(codec, frames, on_frame, timeout):
    _check_image(codec)
    pending = deque()
    submitted = retired = output_bytes = 0
    timeout_ns = int(timeout * 1e9)
    with ExitStack() as stack:
        source = iter(frames)
        if hasattr(source, 'close'):
            stack.callback(source.close)
        # Prime one frame before resetting the queue. Hashing the file and
        # starting ffmpeg can take longer than the device progress timeout.
        frame = next(source, EOF)
        if frame is EOF:
            raise ValueError('The playback source is empty')
        reader = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        codec.reset()
        progress = time.monotonic_ns()
        while frame is not EOF or pending:
            if frame is READING and (not pending or read.done()):
                # Exhaustion also runs the media generator's EOF and hash checks.
                frame = read.result()
                if not pending:
                    progress = time.monotonic_ns()
            if frame is not READING and frame is not EOF and len(pending) < codec.queue_depth:
                reference, packet = frame
                if (not isinstance(packet, bytes) or len(packet) != INPUT_BYTES or
                        not isinstance(reference, bytes) or len(reference) != RAW_BYTES):
                    raise ValueError(f'Expected padded I420 and 1080p YUYV byte strings at {submitted}')
                if submitted >= 1 << 32:
                    raise OverflowError('The driver tag is limited to 32 bits')
                timing = codec.enqueue(packet, submitted, submitted)
                if timing is not None:
                    start, progress = timing
                    if submitted == 0:
                        first = start
                    pending.append((submitted, reference, start))
                    submitted += 1
                    # Never advance the iterator on an EAGAIN retry. Prefetch at
                    # most one extra pair while both LPDDR5 slots are occupied.
                    frame = READING
                    read = reader.submit(next, source, EOF)
                    continue
            if pending and (done := codec.reap()) is not None:
                _, end, job, payload = done
                index, reference, start = pending.popleft()
                if (job.result_tag, job.result_pts) != (index, index):
                    raise RuntimeError(f'Out-of-order playback completion at {index}')
                if ((job.status & 7) != 2 or job.error_code or job.output_bytes != len(payload)
                        or not MIN_RESULT_BYTES <= job.output_bytes <= MAX_RESULT_BYTES):
                    raise RuntimeError(f'Invalid CPR8 completion at {index}, status {job.status:#x}, '
                                       f'error {job.error_code}, bytes {job.output_bytes}')
                on_frame(index, reference, payload, (end - start) / 1e6)
                retired += 1
                output_bytes += len(payload)
                progress = time.monotonic_ns()
                continue
            if frame is EOF and not pending:
                break
            if time.monotonic_ns() - progress > timeout_ns:
                raise TimeoutError(f'SCU200 queue stalled at {submitted} submitted, {retired} retired')
            time.sleep(0.0002)
    elapsed = (end - first) / 1e9
    return dict(frames=retired, elapsed_s=elapsed, fps=retired/elapsed,
                input_bytes=submitted*INPUT_BYTES, output_bytes=output_bytes)


def replay(frames, on_frame, *, device=None, timeout=5.0):
    """Submit media.iter_pairs(...) and call on_frame(index, reference, cpr8, latency_ms).

    Index and PTS are zero-based. Both buffers are immutable bytes. The caller
    parses CPR8 and compares its padded raw picture with the reference. Time is
    measured before a successful enqueue ioctl through userspace receipt of a
    DMA-fenced completion. It includes queueing and host scheduling. A slow
    callback can increase the next observed latency. Measure quality offline.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('timeout must be a positive finite number of seconds')
    if device is None:
        devices = sorted(Path('/dev').glob('scu200-codec-*'))
        if len(devices) != 1:
            raise RuntimeError(f'Expected one SCU200 codec device, found {devices}')
        device, = devices
    with Path(device).open('r+b', buffering=0) as handle:
        stats = _run(Codec(handle.fileno()), frames, on_frame, timeout)
    return dict(device=str(device), **stats)
