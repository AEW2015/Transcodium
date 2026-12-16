"""cam8 matched AV1 and AV2 preview with bounded asynchronous VMAF."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from queue import Full, Queue
import select
from statistics import fmean
import subprocess
from time import monotonic, monotonic_ns

from av1_live import FILE_HEADER, IVF
from av2_benchmark import MODEL, decoder, ffmpeg, latency
from av2_live import decode
from av2_monitor import Rate, metric_binary, score_batch
from cam7 import RAW_BYTES, TICKS, VISIBLE_BYTES
from cam8 import PROFILES


@contextmanager
def _dav1d(binary):
    """Same low-delay path as av1_live, preserving the full visible I420."""
    cmd = [binary, '-nostdin', '-loglevel', 'error', '-xerror', '-probesize', '32',
           '-analyzeduration', '1', '-c:v', 'libdav1d', '-threads', '1',
           '-max_frame_delay', '1', '-flags', 'low_delay', '-f', 'ivf', '-i', 'pipe:0',
           '-filter_threads', '1', '-vf', 'crop=1920:1080:0:0', '-fps_mode', 'passthrough',
           '-threads', '1', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-flush_packets', '1', 'pipe:1']
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0, start_new_session=True) as pipe:
        def picture(index, packet):
            head = (FILE_HEADER if not index else b'') + IVF.pack(len(packet), index)
            data = memoryview(head + packet)
            result = bytearray(VISIBLE_BYTES)
            target = memoryview(result)
            end = monotonic()+3
            while target:
                r, w, _ = select.select([pipe.stdout], [pipe.stdin] if data else [], [],
                                         max(0, end-monotonic()))
                if not r and not w:
                    raise TimeoutError(f'AV1 decode stalled at picture {index}')
                if w:
                    data = data[pipe.stdin.write(data[:4096]):]
                if r:
                    size = pipe.stdout.readinto(target)
                    if not size:
                        raise RuntimeError(f'Incomplete AV1 picture {index}')
                    target = target[size:]
            if data:
                raise RuntimeError('Unexpected extra AV1 output')
            return result
        try:
            yield picture
            pipe.stdin.close()
            if pipe.wait(timeout=3) or pipe.stdout.read(1):
                raise RuntimeError('FFmpeg failed or returned extra AV1 data')
        finally:
            if pipe.poll() is None:
                pipe.kill()


class _Packets:
    """Drive both decoders once per pair. Never discard a reference packet."""
    def __init__(self, queue, worker, dav1d):
        self.queue, self.worker, self.dav1d = queue, worker, dav1d

    def pictures(self):
        for i, pair in enumerate(iter(self.queue.get, None)):
            self.pair = pair
            self.request = self.worker.submit(self.dav1d, i, pair.av1.packet)
            yield pair.av2


class _Peaks:
    """Nominal 30 fps, including the first key even before a sensor interval exists."""
    def __init__(self):
        self.window = deque(maxlen=30)
        self.peak_packet_bytes = 0
        self.peak_30_mbps = None

    def observe(self, size):
        self.peak_packet_bytes = max(self.peak_packet_bytes, size)
        self.window.append(size)
        if len(self.window) == 30:
            self.peak_30_mbps = max(self.peak_30_mbps or 0, 8*sum(self.window)/1e6)


class _Quality:
    """Score identical batches, retaining adjacent pictures for Motion2."""
    def __init__(self, pool, binary, batch, on_score):
        self.pool, self.binary, self.batch, self.on_score = pool, binary, batch, on_score
        self.rows = []
        self.left = self.skipped = self.count = 0
        self.last = self.pending = self.error = None
        self.history = deque(maxlen=30)
        self.sums = [0., 0.]

    def collect(self, wait=False):
        if not self.pending or not (wait or all(f.done() for f in self.pending)):
            return
        jobs, self.pending = self.pending, None
        try:
            a, b = [f.result() for f in jobs]
        except Exception as exc:
            # A failed metric must never hold or corrupt the video.
            self.error = str(exc) or type(exc).__name__
            self.skipped += self.inflight
            self.history.clear()
            self.last = None
            return
        for (sid, x), (other, y) in zip(a, b, strict=True):
            if sid != other:
                raise ValueError('VMAF results came from different camera frames')
            self.history.append((x, y))
            self.sums[0] += x
            self.sums[1] += y
            self.count += 1
            self.last = sid
            if self.on_score:
                self.on_score(sid, x, y)

    def submit(self, count, busy=False):
        if self.pending or self.error or busy:
            self.skipped += count
        else:
            self.inflight = count
            self.pending = [
                self.pool.submit(score_batch, self.binary,
                                 [(sid, raw, pair[k]) for sid, raw, pair in self.rows],
                                 self.left, count) for k in range(2)]
        self.rows = self.rows[-2:]
        self.left = 1

    def observe(self, pair, pictures, busy):
        self.collect()
        self.rows.append((pair.sensor_id, pair.raw, pictures))
        if len(self.rows) == self.batch + self.left + 1:
            self.submit(self.batch, busy)

    def finish(self):
        self.collect(wait=True)
        if len(self.rows) > self.left:
            self.submit(len(self.rows)-self.left)
            self.collect(wait=True)

    def values(self, sensor_id):
        means = tuple(map(fmean, zip(*self.history))) if self.history else (None, None)
        lag = sensor_id-self.last if self.last is not None else None
        return dict(vmaf=means, lag=lag, sampled=bool(self.skipped), score_error=self.error)


def _monitor(queue, av1, av2, binary, render, batch, on_score, latest_only=False, on_pair=None):
    rates = Rate(), Rate()
    peaks = _Peaks(), _Peaks()
    trend = deque(maxlen=150)
    key_history = deque(maxlen=150)
    times, lag = deque(maxlen=1800), deque(maxlen=1800)
    total, keys = [0, 0], [0, 0]
    shown = count = 0
    first = display_job = None

    def present(pictures, completed, values):
        render(*pictures, **values)
        return (monotonic_ns()-completed)*1e-6

    with (_dav1d(av1) as dav1d, ThreadPoolExecutor(1, thread_name_prefix='dav1d') as worker,
          # Linux lowers priority on this thread and its VMAF subprocesses.
          ThreadPoolExecutor(1, thread_name_prefix='score', initializer=os.nice, initargs=(15,)) as pool,
          ThreadPoolExecutor(1, thread_name_prefix='panel') as screen):
        quality = _Quality(pool, binary, batch, on_score)
        stream = _Packets(queue, worker, dav1d)
        for packet, right in decode(stream, av2):
            pair = stream.pair
            if packet is not pair.av2:
                raise ValueError('AVM returned a different picture')
            pictures = stream.request.result(), right
            if first is None:
                first = pair
            count += 1
            mbps = []
            for i, item in enumerate((pair.av1, pair.av2)):
                size = len(item.packet)
                total[i] += size
                keys[i] += int(item.key)
                peaks[i].observe(size)
                fps, value = rates[i].observe(pair.ticks, size)
                mbps.append(value)
            if fps is not None:
                trend.append(tuple(mbps))
            key_history.append((pair.av1.key, pair.av2.key))
            catching_up = queue.qsize() > 1
            quality.observe(pair, pictures, busy=catching_up)
            values = dict(sensor_id=pair.sensor_id, fps=fps, mbps=tuple(mbps),
                          profile=getattr(pair, 'profile', None),
                          peak_30_mbps=tuple(p.peak_30_mbps for p in peaks),
                          peak_packet_bytes=tuple(p.peak_packet_bytes for p in peaks),
                          history=tuple(trend), keys=tuple(key_history),
                          packet_bytes=(len(pair.av1.packet), len(pair.av2.packet)),
                          **quality.values(pair.sensor_id))
            if values['lag'] is not None:
                lag.append(values['lag'])
            if on_pair is not None:
                on_pair(pair, values)
            # Both decoders, counters and score context still see every pair.
            # Always show the first picture and the final, scored picture.
            if latest_only and catching_up and display_job is not None:
                continue
            if display_job is not None:
                if not display_job.done():
                    continue  # never build a backlog of stale JPEGs
                times.append(display_job.result())
            display_job = screen.submit(present, pictures, pair.completed_ns, values)
            shown += 1
        if not count:
            return dict(frames=0)
        times.append(display_job.result())
        scored_live = quality.count
        quality.finish()
        values.update(quality.values(pair.sensor_id))
        render(*pictures, **values, status='FINAL')
    elapsed = (pair.ticks-first.ticks)/TICKS
    return dict(frames=count, first_id=first.sensor_id, last_id=pair.sensor_id,
                sensor_fps=(count-1)/elapsed if elapsed else None,
                missing_ids=pair.sensor_id-first.sensor_id+1-count,
                previews=shown, preview_skipped=count-shown, model=MODEL,
                scored_frames=quality.count, scored_live=scored_live, score_skipped=quality.skipped,
                score_error=quality.error, dma_to_display_submit_ms=latency(times),
                score_lag_frames=latency(lag) if lag else None,
                **{name: dict(native_bytes=total[k], keys=keys[k],
                              mbps_at_30fps=total[k]*240e-6/count,
                              peak_30_mbps=peaks[k].peak_30_mbps,
                              peak_packet_bytes=peaks[k].peak_packet_bytes,
                              mean_vmaf=quality.sums[k]/quality.count if quality.count else None)
                   for k, name in enumerate(('av1', 'av2'))})


def run(source, render, *, batch=6, binary=None, on_score=None, latest_only=False, on_pair=None):
    """Consume paired frames from a cam8 source or an exact-input replay."""
    if not isinstance(batch, int) or not 1 <= batch <= 16:
        raise ValueError('Choose a scoring batch from 1 to 16')
    av1, av2, binary = ffmpeg(), decoder(), binary or metric_binary()
    queue = Queue(maxsize=8)
    previous = None
    count = 0
    with ThreadPoolExecutor(1, thread_name_prefix='dual') as pool:
        monitor = None
        try:
            for frame in source:
                if monitor is not None and monitor.done():
                    monitor.result()
                    raise RuntimeError('Decoder stopped during capture')
                if len(frame.raw) != RAW_BYTES or any(
                        item.sensor_id != frame.sensor_id or item.ticks != frame.ticks
                        for item in (frame.av1, frame.av2)):
                    raise ValueError('Unmatched cam8 camera, AV1 or AV2 input')
                # Archived cam7 replays have no cam8 profile.
                profile = getattr(frame, 'profile', None)
                if profile is not None and profile not in PROFILES:
                    raise ValueError('Unknown cam8 profile')
                if previous is None:
                    if not (frame.av1.key and frame.av2.key):
                        raise ValueError('Both streams must start on a key')
                    monitor = pool.submit(_monitor, queue, av1, av2, binary, render, batch,
                                          on_score, latest_only, on_pair)
                elif profile != getattr(previous, 'profile', None):
                    raise ValueError('Mixed cam8 profiles')
                elif frame.sensor_id != previous.sensor_id+1 or frame.ticks <= previous.ticks:
                    raise ValueError('Missing or out-of-order cam8 picture')
                previous = frame
                try:
                    queue.put_nowait(frame)
                except Full:
                    raise RuntimeError('Dual decoder fell behind. Retry with the host idle.') from None
                count += 1
        except KeyboardInterrupt:
            pass
        finally:
            while monitor is not None and not monitor.done():
                try:
                    queue.put(None, timeout=.1)
                    break
                except Full:
                    continue
            if hasattr(source, 'close'):
                source.close()
        stats = monitor.result() if monitor is not None else dict(frames=0)
        if previous is not None and hasattr(previous, 'profile'):
            stats['profile'] = previous.profile
        if stats['frames'] != count:
            raise RuntimeError('Dual decoder frame count differs from capture')
        return stats


def watch(*, frames=None, device=None, batch=6, low_latency=False, on_pair=None):
    """Update one display. An optional recorder sees every pair before preview selection."""
    from IPython.display import Image, display
    from dual_monitor_view import compact_panel, panel
    from cam8 import camera
    handle = None
    draw = compact_panel if low_latency else panel

    def render(left, right, **values):
        nonlocal handle
        image = Image(data=draw(left, right, **values), format='jpeg')
        if handle is None:
            handle = display(image, display_id=True)
        else:
            handle.update(image)

    return run(camera(2**32 if frames is None else frames, device=device), render,
               batch=batch, latest_only=low_latency, on_pair=on_pair)
