"""Low-latency cam7 preview with independent full-resolution VMAF scoring."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
from statistics import fmean
import subprocess
from time import monotonic_ns

from av2_benchmark import decoder, find_vmaf, latency, MODEL
from av2_live import Stream, decode
from cam7 import CODED, RAW_BYTES, TICKS, VISIBLE, VISIBLE_BYTES, WIDTH, camera


def metric_binary():
    try:
        return find_vmaf()
    except FileNotFoundError:
        local = Path.home()/'amd-docker/scu200/scu-imx477-av1/build/vmaf/vmaf'
        if os.access(local, os.X_OK):
            return str(local)
        raise


def score_batch(binary, rows, left, count):
    """Score a contiguous interval, including neighbors for Motion2."""
    with ExitStack() as stack:
        # Anonymous Linux files are visible only for the lifetime of this job.
        files = [stack.enter_context(os.fdopen(os.memfd_create('av2-'+name), 'w+b'))
                 for name in ('raw', 'decoded', 'scores')]
        ref, dec, report = files
        for i, (sensor_id, raw, picture) in enumerate(rows):
            if sensor_id != rows[0][0]+i or len(picture) != VISIBLE_BYTES:
                raise ValueError('Discontinuous or incomplete AV2 pair')
            if len(raw) != RAW_BYTES:
                raise ValueError('Incomplete camera reference')
            # Discard each padded plane tail without making a full-size copy.
            y, h = WIDTH*CODED, WIDTH*VISIBLE
            ref.write(memoryview(raw)[:h])
            ref.write(memoryview(raw)[y:y+h//4])
            ref.write(memoryview(raw)[y+y//4:y+y//4+h//4])
            dec.write(picture)
        ref.flush()
        dec.flush()
        fds = [f.fileno() for f in files]
        a, b, out = [f'/proc/self/fd/{fd}' for fd in fds]
        cmd = [binary, '-q', '-r', a, '-d', b, '-w', '1920', '-h', '1080', '-p', '420',
               '-b', '8', '--threads', '6', '--json', '--model', f'version={MODEL}', '-o', out]
        run = subprocess.run(cmd, pass_fds=fds, start_new_session=True,
                             capture_output=True, timeout=6)
        if run.returncode:
            raise RuntimeError('VMAF failed. '+run.stderr.decode(errors='replace')[-400:])
        report.seek(0)
        results = json.load(report)['frames']
    if len(results) != len(rows) or not 0 < count <= len(rows)-left:
        raise RuntimeError('Incomplete VMAF batch')
    scores = []
    for i in range(left, left+count):
        item = results[i]
        value = float(item['metrics']['vmaf'])
        if item['frameNum'] != i or not math.isfinite(value) or not 0 <= value <= 100:
            raise RuntimeError('Invalid VMAF score')
        scores.append((rows[i][0], value))
    return scores


class Quality:
    """Keep live scoring bounded. Preserve the real neighbors across batches."""
    def __init__(self, pool, binary, batch, on_score=None):
        self.pool, self.binary, self.batch = pool, binary, batch
        self.on_score = on_score
        self.rows, self.pending, self.recent = [], deque(), deque(maxlen=30)
        self.left = self.count = self.skipped = 0
        self.total = 0.0
        self.last = None

    def collect(self, wait=False):
        while self.pending and (wait or self.pending[0].done()):
            for sensor_id, value in self.pending.popleft().result():
                if self.last is not None and self.last+1 != sensor_id:
                    self.recent.clear()
                self.last = sensor_id
                self.recent.append(value)
                self.count += 1
                self.total += value
                if self.on_score:
                    self.on_score(sensor_id, value)

    def submit(self, count, final=False):
        if len(self.pending) >= 2 and not final:
            self.skipped += count
        else:
            self.pending.append(self.pool.submit(score_batch, self.binary, tuple(self.rows),
                                                 self.left, count))
        self.rows = self.rows[-2:]
        self.left = 1

    def observe(self, frame, picture):
        self.collect()
        self.rows.append((frame.sensor_id, frame.raw, picture))
        if len(self.rows) == self.left+self.batch+1:
            self.submit(self.batch)

    def finish(self):
        self.collect(wait=True)
        if len(self.rows) > self.left:
            self.submit(len(self.rows)-self.left, final=True)
            self.collect(wait=True)

    def current(self, sensor_id):
        if self.last is None:
            return None, None
        return fmean(self.recent), sensor_id-self.last


class Rate:
    """One second at 30 fps. The first timestamp anchors the next 30 packets."""
    def __init__(self):
        self.rows = deque(maxlen=31)

    def observe(self, ticks, size):
        self.rows.append((ticks, size))
        if len(self.rows) == 1:
            return None, None
        seconds = (ticks-self.rows[0][0])/TICKS
        size = sum(v for _, v in self.rows)-self.rows[0][1]
        return (len(self.rows)-1)/seconds, 8e-6*size/seconds


def _monitor(stream, avm, binary, render, batch, on_score):
    rate = Rate()
    times, lag_samples = deque(maxlen=1800), deque(maxlen=1800)
    shown = count = total = keys = 0
    display_job = first = None

    def present(picture, values, completed):
        render(picture, **values)
        return (monotonic_ns()-completed)*1e-6

    with (ThreadPoolExecutor(1, thread_name_prefix='score') as scoring,
          ThreadPoolExecutor(1, thread_name_prefix='screen') as screen):
        quality = Quality(scoring, binary, batch, on_score)
        for frame, picture in decode(stream, avm):
            if first is None:
                first = frame
            if frame.sensor_id != first.sensor_id+count:
                raise RuntimeError('AVM fell behind the camera. Restart for a fresh key.')
            count += 1
            total += len(frame.packet)
            keys += int(frame.key)
            fps, mbps = rate.observe(frame.ticks, len(frame.packet))
            quality.observe(frame, picture)
            score, lag = quality.current(frame.sensor_id)
            if lag is not None:
                lag_samples.append(lag)
            values = dict(sensor_id=frame.sensor_id, fps=fps, mbps=mbps, vmaf=score, lag=lag)
            if display_job is not None:
                if not display_job.done():
                    continue  # never queue stale images behind a busy display
                times.append(display_job.result())
            display_job = screen.submit(present, picture, values, frame.completed_ns)
            shown += 1
        if display_job:
            times.append(display_job.result())
        scored_live = quality.count
        quality.finish()
        if first is None:
            return dict(frames=0)
        score, lag = quality.current(frame.sensor_id)
        render(picture, **dict(values, vmaf=score, lag=lag, status='FINAL'))
    elapsed = (frame.ticks-first.ticks)/TICKS
    return dict(frames=count, first_id=first.sensor_id, last_id=frame.sensor_id,
                sensor_fps=(count-1)/elapsed if elapsed else None,
                av2_mbps_at_30fps=total*240e-6/count, native_bytes=total, keys=keys,
                missing_ids=frame.sensor_id-first.sensor_id+1-count,
                previews=shown, preview_skipped=count-shown, model=MODEL,
                scored_frames=quality.count, scored_live=scored_live, score_skipped=quality.skipped,
                mean_vmaf=quality.total/quality.count if quality.count else None,
                dma_to_display_submit_ms=latency(times),
                score_lag_frames=latency(lag_samples) if lag_samples else None)


def run(source, render, *, batch=6, binary=None, on_score=None):
    """Run a bounded pipeline. The input must start at a key and include raw data."""
    if not isinstance(batch, int) or not 1 <= batch <= 16:
        raise ValueError('Choose a scoring batch from 1 to 16')
    avm = decoder()
    binary = binary or metric_binary()
    stream = Stream(depth=8)
    with ThreadPoolExecutor(1, thread_name_prefix='avm') as pool:
        consumer = pool.submit(_monitor, stream, avm, binary, render, batch, on_score)
        try:
            for frame in source:
                if consumer.done():
                    consumer.result()
                    raise RuntimeError('Decoder stopped during capture')
                if frame.raw is None or (not stream.count and not frame.key):
                    raise ValueError('A paired cam7 stream starting with a key is required')
                stream.publish(frame)
        except KeyboardInterrupt:
            pass
        finally:
            stream.finish()
            if hasattr(source, 'close'):
                source.close()
        stats = consumer.result()
        if stats['frames'] != stream.count:
            raise RuntimeError('Decoder missed camera pictures. Retry with the host idle.')
        return stats


def watch(*, frames=None, device=None, batch=6):
    """Display a single updating notebook panel until interrupted or frames is reached."""
    from IPython.display import Image, display
    from av2_monitor_view import panel
    handle = None

    def render(picture, **values):
        nonlocal handle
        image = Image(data=panel(picture, **values), format='jpeg')
        if handle is None:
            handle = display(image, display_id=True)
        else:
            handle.update(image)

    source = camera(2**32 if frames is None else frames, paired=True, device=device)
    return run(source, render, batch=batch)
