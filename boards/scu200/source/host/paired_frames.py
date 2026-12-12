"""Bounded sensor-identified pairing for independently completed camera streams.

This module deliberately does not infer sensor identity from a submitted job tag.
A transport adapter must construct Completion from validated hardware metadata.
"""
from collections import Counter, OrderedDict
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import time


@dataclass(frozen=True)
class Completion:
    stream: str                 # 'raw' or 'av1'
    epoch: int
    frame_id: int
    timestamp: int              # sensor-clock ticks
    timestamp_hz: int
    width: int
    visible_height: int
    coded_height: int
    payload: bytes
    status: int = 0
    version: int = 1


@dataclass(frozen=True)
class Pair:
    raw: Completion
    av1: Completion


class PairingError(ValueError):
    pass


class Pairer:
    """Pair either arrival order; errors are counted and never silently paired.

    max_pending bounds unmatched IDs. A bounded recent history catches duplicates;
    IDs older than the history's watermark are rejected as stale. Call reset on a
    device reset, even when the device happens to reuse the same epoch value.
    """
    def __init__(self, max_pending=16, history=256):
        if max_pending < 1 or history < max_pending:
            raise ValueError('invalid pairing bounds')
        self.max_pending, self.history = max_pending, history
        self.pending = OrderedDict()
        self.finished = OrderedDict()
        self.counts = Counter()
        self.epoch = None
        self.watermark = -1

    def reset(self, epoch=None):
        self.counts['reset_unmatched'] += len(self.pending)
        self.pending.clear()
        self.finished.clear()
        self.watermark = -1
        self.epoch = epoch
        self.counts['resets'] += 1

    def _fail(self, kind, message):
        self.counts[kind] += 1
        raise PairingError(message)

    def push(self, item):
        if (item.version != 1 or item.stream not in ('raw', 'av1') or
                min(item.epoch, item.frame_id, item.timestamp) < 0 or
                item.timestamp_hz <= 0 or item.width <= 0 or item.width % 2 or
                item.visible_height <= 0 or item.visible_height > item.coded_height or
                item.coded_height % 2):
            self._fail('invalid', 'invalid completion metadata')
        if self.epoch is None:
            self.epoch = item.epoch
        if item.epoch != self.epoch:
            self._fail('epoch_mismatch', 'completion epoch changed without reset')
        key = item.frame_id
        if key in self.finished or (key <= self.watermark and key not in self.pending):
            self._fail('duplicates_or_stale', f'duplicate or stale frame {key}')
        if key not in self.pending:
            if len(self.pending) >= self.max_pending:
                self._fail('queue_overflow', 'unmatched frame queue is full')
            self.pending[key] = {}
        entry = self.pending[key]
        if item.stream in entry:
            self._fail('duplicates_or_stale', f'duplicate {item.stream} frame {key}')
        if item.status or not item.payload:
            del self.pending[key]
            self._remember(key)
            self._fail('failed', f'failed {item.stream} frame {key}, status={item.status:#x}')
        if item.stream == 'raw' and len(item.payload) != item.width * item.coded_height * 3 // 2:
            del self.pending[key]
            self._remember(key)
            self._fail('invalid', f'raw frame {key} has incorrect byte count')
        entry[item.stream] = item
        self.counts[item.stream + '_completions'] += 1
        self.counts[item.stream + '_bytes'] += len(item.payload)
        self.counts['pending_high_water'] = max(self.counts['pending_high_water'], len(self.pending))
        if len(entry) != 2:
            return None
        raw, av1 = entry['raw'], entry['av1']
        del self.pending[key]
        self._remember(key)
        fields = ('epoch', 'frame_id', 'timestamp', 'timestamp_hz', 'width', 'visible_height', 'coded_height')
        if any(getattr(raw, field) != getattr(av1, field) for field in fields):
            self._fail('mismatched_metadata', f'frame {key} metadata differs')
        self.counts['pairs'] += 1
        return Pair(raw, av1)

    def _remember(self, key):
        self.finished[key] = None
        if len(self.finished) > self.history:
            old, _ = self.finished.popitem(last=False)
            self.watermark = max(self.watermark, old)

    def finish(self):
        if self.pending:
            self.counts['missing'] += len(self.pending)
            missing = list(self.pending)
            self.pending.clear()
            raise PairingError(f'missing counterpart for frame IDs {missing}')


class PairRecorder:
    """Write native AV1 and a sensor-timed manifest; optionally retain exact I420."""
    def __init__(self, directory, width, coded_height, *, save_raw=False, av1_sample_frames=None):
        if av1_sample_frames is not None and av1_sample_frames < 1:
            raise ValueError('AV1 sample frame limit must be positive')
        self.path = Path(directory)
        self.path.mkdir(parents=True, exist_ok=False)
        self.av1 = (self.path / 'camera-fpga-av1.ivf').open('w+b')
        self.raw = (self.path / 'reference.i420').open('wb') if save_raw else None
        self.width, self.coded_height = width, coded_height
        self.frames = []
        self.recorded_frames = 0
        self.av1_sample_frames = av1_sample_frames
        self.first = self.last = None
        self.epoch = self.hz = None
        self.started_ns = time.monotonic_ns()
        # IVF timestamps use sensor ticks, with the first capture at zero.
        self.av1.write(struct.pack('<4sHH4sHHIIII', b'DKIF', 0, 32, b'AV01', width,
                                   coded_height, 1, 1, 0, 0))

    def write(self, pair):
        raw, av1 = pair.raw, pair.av1
        if (raw.width, raw.coded_height) != (self.width, self.coded_height):
            raise ValueError('recording geometry changed')
        if self.first is None:
            self.first, self.epoch, self.hz = raw.timestamp, raw.epoch, raw.timestamp_hz
            if self.hz > 0xffffffff:
                raise ValueError('timestamp frequency exceeds IVF timebase')
        elif (raw.epoch != self.epoch or raw.timestamp_hz != self.hz or
              raw.timestamp <= self.last or raw.frame_id <= self.frames[-1]['frame_id']):
            raise ValueError('recording requires ordered IDs and increasing capture timestamps in one epoch')
        pts = raw.timestamp - self.first
        keep_av1 = self.av1_sample_frames is None or self.recorded_frames < self.av1_sample_frames
        if keep_av1:
            self.av1.write(struct.pack('<IQ', len(av1.payload), pts))
            self.av1.write(av1.payload)
            self.recorded_frames += 1
        offset = self.raw.tell() if self.raw else None
        if self.raw:
            self.raw.write(raw.payload)
        self.frames.append(dict(frame_id=raw.frame_id, epoch=raw.epoch,
                                capture_timestamp=raw.timestamp, capture_timestamp_hz=raw.timestamp_hz,
                                pts=pts, av1_packet_bytes=len(av1.payload), av1_recorded=keep_av1,
                                reference_offset=offset))
        self.last = raw.timestamp

    def close(self, counters=None):
        self.av1.seek(16)
        self.av1.write(struct.pack('<IIII', self.hz or 1, 1, self.recorded_frames, 0))
        self.av1.close()
        if self.raw:
            self.raw.close()
        duration = (self.last - self.first) / self.hz if len(self.frames) > 1 else 0
        manifest = dict(schema_version=2, capture_clock='sensor', time_base=[1, self.hz or 1],
                        av1_path='camera-fpga-av1.ivf', reference_path='reference.i420' if self.raw else None,
                        av1_recorded_frames=self.recorded_frames,
                        measured_capture_fps=(len(self.frames) - 1) / duration if duration else 0,
                        elapsed_host_s=(time.monotonic_ns() - self.started_ns) / 1e9,
                        counters=dict(counters or {}), frames=self.frames)
        (self.path / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        return manifest


def parse_cpr3(payload, epoch):
    """Adapt a CPR3 combined output to independent logical completions.

    Epoch is supplied by the host acquisition/reset boundary: CPR3 itself does
    not transport a hardware reset generation. Both halves share metadata.
    """
    return _parse_paired(payload, epoch, 3, raw_first=False)


def parse_cpr5(payload, epoch):
    """Adapt the combined raw-first CPR5 result."""
    return _parse_paired(payload, epoch, 5, raw_first=True)


def _parse_paired(payload, epoch, expected_version, *, raw_first):
    expected_magic = f'CPR{expected_version}'.encode('ascii')
    footer = struct.Struct('<QQI12s4sHHIIHHH10s')
    if len(payload) < footer.size:
        raise PairingError(f'truncated {expected_magic.decode()} footer')
    (frame_id, timestamp, hz, reserved, magic, version, size, av1_bytes, raw_bytes,
     width, visible, coded, tail) = footer.unpack_from(payload, len(payload) - footer.size)
    if (magic != expected_magic or version != expected_version or size != footer.size or any(reserved) or
            any(tail) or not av1_bytes or av1_bytes + raw_bytes + size != len(payload)):
        raise PairingError(f'invalid {expected_magic.decode()} footer or lengths')
    common = dict(epoch=epoch, frame_id=frame_id, timestamp=timestamp, timestamp_hz=hz,
                  width=width, visible_height=visible, coded_height=coded)
    av1_start = raw_bytes if raw_first else 0
    raw_start = 0 if raw_first else av1_bytes
    av1 = Completion(stream='av1', payload=bytes(payload[av1_start:av1_start + av1_bytes]), **common)
    raw = Completion(stream='raw', payload=bytes(payload[raw_start:raw_start + raw_bytes]), **common)
    return (raw, av1) if raw_first else (av1, raw)
