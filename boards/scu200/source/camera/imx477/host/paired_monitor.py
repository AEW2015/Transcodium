"""Score every SCU200 sensor-timed pair while capture is running."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
from queue import Queue, Full
from statistics import fmean
import time

import cv2
from live_cam3 import live, visible_i420, YUV420_BYTES
from rolling_vmaf import find_vmaf, window_report
from paired_monitor_view import panel, jpeg


@dataclass(frozen=True)
class Sample:
    index: int
    sensor_id: int
    tick: int
    tick_hz: int
    raw_bytes: int
    av1_bytes: int
    vmaf: float


def metrics(rows, *, window=30):
    """Time intervals end at the last frame. Count only their arriving payloads."""
    n = len(rows)
    if not n or window < 1:
        raise ValueError("Expected a positive window of scored frames")
    first = max(0, n-1-window)
    anchor, last = rows[first], rows[-1]
    interval = rows[first+1:]
    elapsed = (last.tick-anchor.tick) / last.tick_hz
    if interval and elapsed <= 0:
        raise ValueError("Non-increasing sensor ticks")
    scale = 8e-6 / elapsed if elapsed else 0
    return dict(frames=n, frame_id=last.sensor_id, frame_vmaf=last.vmaf,
                raw_bytes=last.raw_bytes, av1_bytes=last.av1_bytes,
                mean_vmaf=fmean(s.vmaf for s in rows[-window:]),
                fps=len(interval)/elapsed if elapsed else None,
                raw_mbps=scale*sum(s.raw_bytes for s in interval) if interval else None,
                av1_mbps=scale*sum(s.av1_bytes for s in interval) if interval else None,
                gaps=last.sensor_id-rows[0].sensor_id+1-n)


def score_batch(binary, inputs, left, count):
    # Motion2 uses both adjacent pictures. Give each batch its real neighbors,
    # then discard their scores so a cut never resets motion in a scored row.
    report = window_report(binary, [(a, b) for _, a, b in inputs],
                           planar_input=True, threads=6)
    scores = [item['metrics']['vmaf'] for item in report['frames']][left:left+count]
    if len(scores) != count or not all(map(math.isfinite, scores)):
        raise RuntimeError("Incomplete live VMAF result")
    return scores


class Monitor:
    """One ordered scorer, with separate bounded queues for scoring and display."""
    batch = 8

    def __init__(self, output, binary, display, frames):
        self.output, self.binary, self.display = output, binary, display
        self.frames = frames
        self.rows = []
        self.history = []
        self.received = self.skips = 0
        self.buffer = []
        self.left = 0
        self.pending = deque()
        # VMAF finishes in bursts. Leave room for one batch of jitter and
        # for the next burst while the previous frames are being displayed.
        self.screen = Queue(maxsize=3*self.batch)
        self.updates = []
        self.problem = None
        self.batches = []

    def observe(self, pair, decoded):
        # Keep expensive work off the recording and decode threads. An
        # overload invalidates the measurement instead of skipping samples.
        if self.problem is not None:
            return
        try:
            raw = pair.raw
            if (raw.width, raw.visible_height, raw.coded_height) != (1920,1080,1088):
                raise ValueError("Expected 1080p with eight padding rows")
            if len(decoded) != YUV420_BYTES or raw.frame_id != pair.av1.frame_id:
                raise ValueError("Unmatched picture")
            info = (self.received, raw.frame_id, raw.timestamp, raw.timestamp_hz,
                    len(raw.payload), len(pair.av1.payload))
            self.received += 1
            self.buffer.append((info, visible_i420(raw.payload), decoded))
            if len(self.buffer) == self.left+self.batch+1:
                self.submit(self.batch)
                self.buffer = self.buffer[-2:]
                self.left = 1
        except Exception as exc:
            self.problem = exc

    def submit(self, count):
        while self.pending and self.pending[0].done():
            self.pending.popleft().result()
        if len(self.pending) >= 6:
            raise RuntimeError("Live VMAF fell behind by six batches. The recording is preserved.")
        self.pending.append(self.pool.submit(self.score, self.buffer, self.left, count))

    def score(self, items, left, count):
        scores = score_batch(self.binary, items, left, count)
        with (self.output/'live.csv').open('a', newline='') as f:
            writer = csv.writer(f)
            if not self.rows:
                writer.writerow([*Sample.__annotations__, 'fps', 'raw_mbps', 'av1_mbps', 'vmaf30'])
            for (info, raw, decoded), score in zip(items[left:left+count], scores, strict=True):
                sample = Sample(*info, score)
                if sample.index != len(self.rows):
                    raise RuntimeError("Live score sequence changed")
                if self.rows and (sample.tick <= self.rows[-1].tick or
                                  sample.tick_hz != self.rows[-1].tick_hz or
                                  sample.sensor_id <= self.rows[-1].sensor_id):
                    raise RuntimeError("Out-of-order sensor metadata")
                self.rows.append(sample)
                stats = metrics(self.rows)
                writer.writerow((*info, f"{score:.6f}", stats['fps'], stats['raw_mbps'],
                                 stats['av1_mbps'], stats['mean_vmaf']))
                if self.display:
                    t = (sample.tick-self.rows[0].tick)/sample.tick_hz
                    self.history.append((t, stats['av1_mbps'], sample.vmaf))
                    view = (raw, decoded, stats, sample)
                    try:
                        self.screen.put_nowait(view)
                    except Full:
                        # Only a screen refresh may be skipped. Preserve the
                        # final pair and every score even on slow front ends.
                        self.skips += 1
                        if sample.index == self.frames-1:
                            self.screen.put(view, timeout=5)
        self.batches.append(dict(scored=len(self.rows), decoded=self.received,
                                 elapsed_s=round(time.monotonic()-self.started, 4)))

    def present(self):
        origin = None
        while True:
            item = self.screen.get()
            if item is None:
                break
            raw, decoded, stats, sample = item
            if origin is None:
                first = sample
                # Three frames of lead absorb variations in batch runtime.
                origin = time.monotonic() + min(3, self.frames-1)/30
            # Use the recorded sensor clock, not a delay added after rendering.
            # A long stall should not cause a burst of catch-up updates.
            deadline = origin + (sample.tick-first.tick)/sample.tick_hz
            if len(self.updates) >= 2:
                recent = self.updates[-31:]
                stats['sent_fps'] = (len(recent)-1)/(recent[-1]['sent_s']-recent[0]['sent_s'])
            canvas = panel(raw, decoded, stats, self.frames,
                           history=self.history[:sample.index+1],
                           mode="SAVED" if stats['frames'] == self.frames else "LIVE")
            data = jpeg(canvas, preview=sample.index+1 != self.frames)
            now = time.monotonic()
            if now-deadline > 1/30:
                origin += now-deadline
                deadline = now
            time.sleep(max(0, deadline-now))
            self.display(data, stats)
            self.updates.append(dict(index=sample.index, sensor_id=sample.sensor_id,
                                     sent_s=time.monotonic()-self.started, jpeg_bytes=len(data)))

    def display_report(self):
        times = [u['sent_s'] for u in self.updates]
        gaps = [b-a for a,b in zip(times,times[1:])]
        return dict(display_updates=len(times), skipped_updates=self.skips,
                    sent_fps=len(gaps)/(times[-1]-times[0]) if gaps else None,
                    max_update_gap_ms=1000*max(gaps) if gaps else None,
                    gaps_over_50ms=sum(g > .05 for g in gaps),
                    jpeg_bytes=sum(u['jpeg_bytes'] for u in self.updates))

    def run(self, device, save_raw, *, required_format=None, cam6_profile=None):
        self.started = time.monotonic()
        with (ThreadPoolExecutor(max_workers=1, thread_name_prefix="vmaf") as pool,
              ThreadPoolExecutor(max_workers=1, thread_name_prefix="display") as screen):
            self.pool = pool
            presenter = screen.submit(self.present)
            try:
                capture = live(device, self.output, frames=self.frames, queue_capacity=96,
                               raw_sha256=True, save_raw=save_raw, on_decoded=self.observe,
                               required_format=required_format, cam6_profile=cam6_profile)
                if self.problem is not None:
                    raise self.problem
                if len(self.buffer) > self.left:
                    self.submit(len(self.buffer)-self.left)
                for future in self.pending:
                    future.result()
            finally:
                # Finish the ordered scoring lane before closing the screen.
                pool.shutdown(wait=True, cancel_futures=True)
                if not presenter.done():
                    self.screen.put(None, timeout=5)
                presenter.result()
        if len(self.rows) != self.frames or capture['counters']['decoded'] != self.frames:
            raise RuntimeError("Incomplete capture or VMAF calculation")
        manifest = capture['manifest']
        summary = metrics(self.rows, window=self.frames)
        if not math.isclose(summary['fps'], manifest['measured_capture_fps'], rel_tol=1e-9):
            raise RuntimeError("Unexpected sensor cadence")
        values = sorted(row.vmaf for row in self.rows)
        summary.update(min_vmaf=values[0], p05_vmaf=values[math.ceil(len(values)*.05)-1],
                       at_or_below_90=sum(v <= 90 for v in values),
                       model='vmaf_v0.6.1', camera_format=capture['camera_format'],
                       start_id=self.rows[0].sensor_id, counters=capture['counters'],
                       **self.display_report(),
                       scored_before_last_decode=max((b['scored'] for b in self.batches
                                                       if b['decoded'] < self.frames), default=0))
        (self.output/'batches.json').write_text(json.dumps(self.batches, indent=2)+'\n')
        (self.output/'updates.json').write_text(json.dumps(self.updates, indent=2)+'\n')
        (self.output/'live.json').write_text(json.dumps(summary, indent=2)+'\n')
        return summary, self.rows


def capture_live(device, output, display=None, *, frames=300, save_raw=True, required_format=None, cam6_profile=None):
    """Capture fresh camera pairs using the loaded image and a new job queue."""
    if frames < 2:
        raise ValueError("Need at least two frames for sensor-timed rates")
    cv2.setNumThreads(1)
    return Monitor(Path(output), find_vmaf(), display, frames).run(
        device, save_raw, required_format=required_format, cam6_profile=cam6_profile)
