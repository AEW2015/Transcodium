"""SCU200 J31 AV2 paired DMA, with the same source word order as cam6."""
from dataclasses import dataclass
from pathlib import Path
import struct
from time import monotonic_ns

from cam6 import (CODED, MAX_RESULT_BYTES, MIN_RESULT_BYTES, RAW_BYTES,
                  RAW_RECORDS, RECORD, VISIBLE, WIDTH, PairingError, _planar)
from capture import Codec, queued_results

# Import before the first live enqueue. Loading NumPy in the completion loop
# can take longer than a sensor frame and cause an immediate gap.
try:
    import numpy as np
except ImportError:
    np = None

TICKS = 187_500_000
FOOTER = struct.Struct('<QQIIII4sHHIIHHHHII')
FILE = struct.Struct('<4sHH4sHHIIII')
FRAME = struct.Struct('<IQ')
KEY, PATTERN, ABORT, ERROR = 1, 2, 4, 8
TILE_DC, TILE_AC = 2, 3
VISIBLE_BYTES = WIDTH * VISIBLE * 3 // 2


@dataclass(frozen=True)
class Picture:
    sensor_id: int
    ticks: int
    key: bool
    first_cycles: int
    last_cycles: int
    qindex: int
    packet: bytes
    raw: bytes | None
    completed_ns: int
    packet_ns: int
    layout: int = TILE_DC


def ivf_header(count=0):
    return FILE.pack(b'DKIF', 0, FILE.size, b'AV02', WIDTH, CODED, 30, 1, count, 0)


def crop(raw):
    """Drop separate Y, U and V plane tails. Never trim the end of I420 as one unit."""
    if len(raw) != RAW_BYTES:
        raise PairingError('Expected a padded 1920 × 1088 I420 picture')
    y = WIDTH * CODED
    visible = WIDTH * VISIBLE
    v = y + y // 4
    return raw[:visible] + raw[y:y+visible//4] + raw[v:v+visible//4]


def _planar_numpy(payload, indices):
    """Extract padded I420 directly from tag-zero CPR7 records."""
    visible_records = VISIBLE_BYTES // 128
    if len(indices) != RAW_RECORDS or not np.all(payload[indices[visible_records:]] == 128):
        raise PairingError('Invalid CPR7 I420 padding')

    # A pair of visible lines occupies 45 whole 128-byte records. The
    # first 15 hold even Y. Each 16-byte group in the rest holds eight
    # odd Y samples followed by four U and four V. Gather records before
    # reshaping so intervening entropy records never enter the picture.
    pairs, blocks, groups = VISIBLE // 2, WIDTH // 128, WIDTH // 8
    rows = indices[:visible_records].reshape(pairs, 3 * blocks)
    picture = np.empty(RAW_BYTES, dtype=np.uint8)
    y_end = WIDTH * CODED
    y = picture[:y_end].view('<u8').reshape(CODED, groups)
    uv = picture[y_end:].view('<u4').reshape(2, CODED // 2, groups)
    y[:VISIBLE:2] = payload[rows[:, :blocks]].view('<u8').reshape(pairs, groups)
    odd = payload[rows[:, blocks:]].reshape(pairs, 2 * WIDTH)
    y[1:VISIBLE:2] = odd.view('<u8')[:, ::2]
    uv[0, :pairs] = odd.view('<u4')[:, 2::4]
    uv[1, :pairs] = odd.view('<u4')[:, 3::4]
    y[VISIBLE:].view('u1').fill(128)
    uv[:, pairs:].view('u1').fill(128)
    return picture.tobytes()


def _records(body, size, paired):
    # A structured view avoids Python work on all 24,480 raw blocks per frame.
    if np is None:
        tile, words = bytearray(), bytearray()
        for tag, data in RECORD.iter_unpack(body):
            if tag == 1:
                tile.extend(data)
            elif tag == 0:
                if paired:
                    words.extend(data)
            else:
                raise PairingError('Unknown CPR7 tag')
        if len(tile) != (size + 127) // 128 * 128 or any(tile[size:]):
            raise PairingError('Invalid CPR7 tile count or padding')
        return bytes(tile[:size]), _planar(words) if paired else None
    records = np.frombuffer(body, dtype=[('tag', '<u8'), ('payload', 'u1', 128)])
    tags = records['tag']
    indices, = np.nonzero(tags)
    if len(indices) != (size + 127) // 128 or not np.all(tags[indices] == 1):
        raise PairingError('Invalid CPR7 record tags or counts')
    data = records['payload'][indices].tobytes()
    if any(data[size:]):
        raise PairingError('Nonzero CPR7 tile padding')
    raw = _planar_numpy(records['payload'], np.flatnonzero(tags == 0)) if paired else None
    return data[:size], raw


class Parser:
    """Each queue reset or stream discontinuity requires another key."""

    def __init__(self, *, paired, pack=None):
        self.qindex = None
        if pack is None:
            from av2_packet import QINDEX, packet as pack
            self.qindex = QINDEX
        self.pack, self.paired = pack, paired
        self.previous = None

    def parse(self, payload, completed_ns):
        last, self.previous = self.previous, None
        view = memoryview(payload).cast('B')
        if not MIN_RESULT_BYTES <= len(view) <= MAX_RESULT_BYTES:
            raise PairingError('CPR7 completion outside DMA bounds')
        body = view[:-FOOTER.size]
        (sensor_id, ticks, hz, flags, first, final, magic, version, footer_size,
         size, raw_bytes, width, visible, coded, layout, qindex, reserved) = FOOTER.unpack_from(view, len(body))
        if ((magic, version, footer_size, hz) != (b'CPR7', 7, FOOTER.size, TICKS)
                or layout not in (TILE_DC, TILE_AC)
                or (width, visible, coded, raw_bytes) != (WIDTH, VISIBLE, CODED, RAW_BYTES)
                or reserved or qindex > 255 or first > final):
            raise PairingError('Invalid CPR7 footer or incompatible encoder layout')
        if self.qindex is not None and self.qindex != qindex:
            raise PairingError('CPR7 qindex disagrees with the AV2 packetizer')
        if flags & ~KEY:
            raise PairingError(f'CPR7 pattern, abort, error or unknown status {flags:#x}')
        if not size or len(body) != (RAW_RECORDS + (size + 127) // 128) * RECORD.size:
            raise PairingError('CPR7 payload length mismatch')
        key = bool(flags & KEY)
        if last is None:
            if not key:
                raise PairingError('Need a keyframe before accepting an inter picture')
        else:
            last_id, last_ticks, last_index, last_qindex, last_layout = last
            if ticks <= last_ticks or sensor_id <= last_id:
                raise PairingError('Non-monotone CPR7 ID or timestamp')
            if sensor_id != last_id + 1:
                raise PairingError(f'Missing {sensor_id - last_id - 1} sensor IDs before {sensor_id}')
            if last_layout != layout:
                raise PairingError('Encoder layout changed during capture')
            if last_qindex != qindex:
                raise PairingError('Encoder operating point changed during capture')
        index = 0 if key else last_index + 1
        tile, raw = _records(body, size, self.paired)
        packet = self.pack(tile, index, ac=True) if layout == TILE_AC else self.pack(tile, index)
        self.previous = sensor_id, ticks, index, qindex, layout
        return Picture(sensor_id, ticks, key, first, final, qindex, packet, raw,
                       completed_ns, monotonic_ns(), layout)


class Camera(Codec):
    def payload(self, job):
        if ((job.status & 7) != 2 or job.error_code
                or not MIN_RESULT_BYTES <= job.output_bytes <= self.capacity):
            raise PairingError(f'Bad cam7 completion {job.status:#x}, error {job.error_code:#x}')
        # Valid until the next dequeue. Parser copies all data it retains.
        return memoryview(self.output).cast('B')[:job.output_bytes].toreadonly()


def camera(frames, *, paired, device=None):
    if frames < 1:
        raise ValueError('Specify a positive frame count')
    if device is None:
        devices = list(Path('/dev').glob('scu200-codec-*'))
        if len(devices) != 1:
            raise RuntimeError(f'Expected one SCU200 codec device. Found {devices}')
        device, = devices
    with Path(device).open('r+b', buffering=0) as handle:
        codec = Camera(handle.fileno())
        if (codec.input_format.to_bytes(4, 'little') != b'cam7'
                or codec.capacity < MIN_RESULT_BYTES or codec.queue_depth != 2):
            raise PairingError('Load the J31 cam7 AV2 diagnostic image on SCU200 Rev B')
        parser = Parser(paired=paired)
        codec.reset()
        requests = queued_results(codec, [dict(size=4, offset=0)], b'cam7', frames, first_pts=0, start=0, pace_fps=None)
        for tag, _, _, _, _, _, _, completed, job, payload in requests:
            if (job.result_tag, job.result_pts) != (tag, tag):
                raise PairingError('Out-of-order cam7 result')
            yield parser.parse(payload, completed)
