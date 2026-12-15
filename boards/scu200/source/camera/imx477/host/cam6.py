"""Decode a CPR6 DMA result from the on-chip streaming AV1 encoder."""
from pathlib import Path
from runpy import run_path
import struct
import sys

_DRIVER = str(Path(__file__).resolve().parents[3] / 'host')
if _DRIVER not in sys.path:
    sys.path.insert(0, _DRIVER)
from paired_frames import Completion, PairingError

_PACKER = Path(__file__).resolve().parents[1] / 'ports/su45/host/pack.py'
_frame_header = run_path(str(_PACKER))['frame_header']
_IVF_FRAME_SIZE = struct.calcsize('<IQ')

# Each record has a 64-bit little-endian type and 128 bytes of data.
# The reserved footer bytes are unpacked so corrupt values are visible.
RECORD = struct.Struct('<Q128s')
_TAG = struct.Struct('<Q128x')
FOOTER = struct.Struct('<QQII8s4sHHIIHHHHII')
WIDTH, VISIBLE, CODED = 1920, 1080, 1088
RAW_BYTES = WIDTH * CODED * 3 // 2
RAW_RECORDS = RAW_BYTES // 128
MIN_RESULT_BYTES = (RAW_RECORDS + 1) * RECORD.size + FOOTER.size
MAX_RESULT_BYTES = 4 * 1024 * 1024  # One queued driver output slot.
KEY, PATTERN = 1, 2
FIXED_TAG, ADAPTIVE_TAG = 56, 0x8038


def _planar(source):
    """Reorder imx477_av1_source handshakes into a padded planar I420 picture."""
    visible = WIDTH * VISIBLE * 3 // 2
    if source[visible:] != b'\x80' * (RAW_BYTES - visible):
        raise PairingError('Invalid CPR6 I420 padding')
    picture = bytearray(b'\x80') * RAW_BYTES
    # The source supplies an even Y row, then two Y words, one Cb and
    # one Cr word for each eight pixels on the odd row. Move whole words
    # to keep all four bytes intact. The plane tails contain neutral 128.
    words = memoryview(source).cast('I')
    target = memoryview(picture).cast('I')
    line = WIDTH // 4
    y_end = CODED * line
    u_end = y_end + y_end // 4
    for row in range(VISIBLE // 2):
        start = row * 3 * line
        y = target[row * 2 * line:(row + 1) * 2 * line]
        y[:line] = words[start:start + line]
        odd = words[start + line:start + 3 * line]
        y[line::2] = odd[0::4]
        y[line+1::2] = odd[1::4]
        c = row * line // 2
        target[y_end+c:y_end+c+line//2] = odd[2::4]
        target[u_end+c:u_end+c+line//2] = odd[3::4]
    return bytes(picture)


def _validate(payload, *, allow_pattern=False):
    view = memoryview(payload).cast('B')
    if len(view) < MIN_RESULT_BYTES:
        raise PairingError('Truncated CPR6 result')
    if len(view) > MAX_RESULT_BYTES:
        raise PairingError('CPR6 result exceeds the DMA slot')
    body = view[:-FOOTER.size]
    (frame_id, ticks, hz, flags, reserved, magic, version, size, tile_bytes, raw_bytes,
     width, visible, coded, inter_ac, refresh, tail) = FOOTER.unpack_from(view, len(body))
    if ((magic, version, size, hz) != (b'CPR6', 6, FOOTER.size, 187500000)
            or flags & ~(KEY | PATTERN) or any(reserved) or tail
            or (raw_bytes, width, visible, coded) != (RAW_BYTES, WIDTH, VISIBLE, CODED)
            or inter_ac not in (FIXED_TAG, ADAPTIVE_TAG) or refresh != 32768):
        raise PairingError('Invalid CPR6 footer or unexpected encoder profile')
    if flags & PATTERN and not allow_pattern:
        raise PairingError('The cam6 source is a test pattern. Select the live J31 camera.')
    tile_records = (tile_bytes + 127) // 128
    if not tile_bytes or len(body) != (RAW_RECORDS + tile_records) * RECORD.size:
        raise PairingError('Invalid CPR6 result length')
    return body, frame_id, ticks, bool(flags & KEY), inter_ac == ADAPTIVE_TAG, tile_bytes


def _tile_blocks(body, count):
    """Use a view for tags. Copy only the requested 128-byte tile blocks."""
    try:
        import numpy as np
    except ImportError:
        tile = bytearray()
        for i, (kind,) in enumerate(_TAG.iter_unpack(body)):
            if kind == 1:
                if len(tile) >= count * 128:
                    raise PairingError('Too many CPR6 tile records')
                end = (i + 1) * RECORD.size
                tile.extend(body[end-128:end])
            elif kind != 0:
                raise PairingError('Unknown CPR6 record type')
        return memoryview(tile)

    records = np.frombuffer(body, dtype=[('kind', '<u8'), ('data', 'u1', 128)])
    kinds = records['kind']
    if kinds.max() > 1:
        raise PairingError('Unknown CPR6 record type')
    indices, = np.nonzero(kinds == 1)
    if len(indices) != count:
        raise PairingError('Invalid CPR6 record count')
    return memoryview(records['data'][indices]).cast('B')


def _packet(tile, tile_bytes, key):
    if len(tile) != (tile_bytes + 127) // 128 * 128 or any(tile[tile_bytes:]):
        raise PairingError('Invalid CPR6 record count or tile padding')
    # PairRecorder and the live decoder add their own IVF packet prefixes.
    header = _frame_header(0, tile_bytes, key=key)
    return header[_IVF_FRAME_SIZE:] + tile[:tile_bytes]


def parse_av1(payload) -> tuple[int, int, bool, bool, bytes]:
    """Return frame ID, sensor ticks, key flag, adaptive flag and one native AV1 packet.

    Accept either known live camera profile. Check every record tag and the
    tile padding, skipping the raw pixel data and its padding entirely.
    """
    body, frame_id, ticks, key, adaptive, size = _validate(payload)
    tile = _tile_blocks(body, (size + 127) // 128)
    return frame_id, ticks, key, adaptive, _packet(tile, size, key)


def parse_cpr6(payload, epoch, *, allow_pattern=False, adaptive=False):
    """Validate one pair against the requested encoder profile.

    Bit 15 of the cutoff field identifies the adaptive 48/56/64 experiment.
    Both profiles reject the other profile and synthetic RAW12 by default.
    """
    body, frame_id, ticks, key, profile, tile_bytes = _validate(payload, allow_pattern=allow_pattern)
    if profile != bool(adaptive):
        raise PairingError('Invalid CPR6 footer or unexpected encoder profile')
    raw, tile = bytearray(), bytearray()
    for kind, block in RECORD.iter_unpack(body):
        if kind == 0:
            raw += block
        elif kind == 1:
            tile += block
        else:
            raise PairingError('Unknown CPR6 record type')
    if len(raw) != RAW_BYTES:
        raise PairingError('Invalid CPR6 raw record count')
    packet = _packet(memoryview(tile), tile_bytes, key)
    common = dict(epoch=epoch, frame_id=frame_id, timestamp=ticks, timestamp_hz=187500000,
                  width=WIDTH, visible_height=VISIBLE, coded_height=CODED)
    return (Completion(stream='raw', payload=_planar(raw), **common),
            Completion(stream='av1', payload=packet, **common))


class CameraProfile:
    """Lock a diagnostic recording to its first validated CPR6 cutoff tag."""
    def __init__(self, adaptive=None):
        self.adaptive = adaptive

    def __call__(self, payload, epoch):
        adaptive = self.adaptive
        if adaptive is None:
            if len(payload) < MIN_RESULT_BYTES:
                raise PairingError('Truncated CPR6 result')
            adaptive = FOOTER.unpack_from(payload, len(payload)-FOOTER.size)[13] == ADAPTIVE_TAG
        pair = parse_cpr6(payload, epoch, adaptive=adaptive)
        self.adaptive = adaptive
        return pair

    def save(self, output):
        import json
        if self.adaptive is None:
            raise ValueError('No camera profile received')
        profile = dict(cutoff_tag=ADAPTIVE_TAG if self.adaptive else FIXED_TAG, adaptive=self.adaptive)
        (Path(output)/'profile.json').write_text(json.dumps(profile, indent=2)+'\n')
