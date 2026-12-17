"""One SCU200 J31 DMA completion per shared raw, AV1 and AV2 picture."""
from dataclasses import dataclass
from pathlib import Path
import struct
from time import monotonic_ns

from av2_packet import GOP_LIMIT, QINDEX, packet as av2_packet
from cam6 import (ADAPTIVE_TAG, MAX_RESULT_BYTES, RAW_BYTES, RAW_RECORDS, RECORD,
                  PairingError, _packet as av1_packet, _planar)
from cam7 import TICKS, TILE_AC, _planar_numpy, np
from capture import Codec, queued_results

# CPR8 fixes 1920x1088 I420 with 1080 visible lines. All profiles use the
# adaptive AV1 cutoff and key qindex 80. Layouts 4 through 7 share inter Q128.
FOOTER = struct.Struct('<QQIIII4sHHIIIIII')
PROFILE = (ADAPTIVE_TAG << 16) | (TILE_AC << 8) | QINDEX
PROFILE_MOTION = (ADAPTIVE_TAG << 16) | (4 << 8) | QINDEX
PROFILE_BURST = (ADAPTIVE_TAG << 16) | (5 << 8) | QINDEX
PROFILE_DETAIL = (ADAPTIVE_TAG << 16) | (6 << 8) | QINDEX
PROFILE_ADAPTIVE = (ADAPTIVE_TAG << 16) | (7 << 8) | QINDEX
PROFILES_BY_NAME = {'legacy': PROFILE, 'motion': PROFILE_MOTION,
                    'burst': PROFILE_BURST, 'detail': PROFILE_DETAIL,
                    'adaptive': PROFILE_ADAPTIVE}
PROFILES = tuple(PROFILES_BY_NAME.values())
DETAIL_PROFILES = (PROFILE_DETAIL, PROFILE_ADAPTIVE)
BURST_PROFILES = (PROFILE_BURST, *DETAIL_PROFILES)
MOTION_PROFILES = (PROFILE_MOTION, *BURST_PROFILES)
AV1_KEY, PATTERN, AV2_KEY = 1, 2, 4
MIN_RESULT_BYTES = (RAW_RECORDS + 2) * RECORD.size + FOOTER.size
MAX_AV2_TILE = 389999


def packet_for_profile(tile, index, profile):
    """Only layout 7 updates AV2 probabilities within the tile."""
    if profile not in PROFILES:
        raise PairingError('Unknown CPR8 profile')
    return av2_packet(tile, index, ac=True, motion=profile in MOTION_PROFILES,
                      adaptive=profile == PROFILE_ADAPTIVE)


def recorded_profile(capture):
    """Check saved footer IDs. Motion, burst and detail share AV2 packet headers."""
    # The earliest Verilator-only fixtures predate the profile field and
    # used Q80 for all pictures. Never infer an ID for physical captures.
    default = PROFILE if capture.get('source') == 'cam8 Verilator' else None
    profile = capture.get('profile', default)
    if profile not in PROFILES:
        raise ValueError('Unknown recorded CPR8 profile')
    # Layout 3/4 archives predate the per-picture copy of the footer ID.
    row_default = None if profile in BURST_PROFILES else profile
    if any(row.get('profile', row_default) != profile for row in capture['rows']['AV02']):
        raise ValueError('Recorded CPR8 footer and capture profiles disagree')
    return profile


@dataclass(frozen=True)
class Encoded:
    sensor_id: int
    ticks: int
    completed_ns: int
    packet_ns: int
    first_cycles: int
    last_cycles: int
    key: bool
    packet: bytes
    tile_bytes: int
    index: int


@dataclass(frozen=True)
class Picture:
    sensor_id: int
    ticks: int
    raw: bytes
    completed_ns: int
    packet_ns: int
    av1: Encoded
    av2: Encoded
    profile: int = PROFILE


def _records(body, size1, size2):
    """Validate all tags, counts and padding before exposing either codec."""
    count1, count2 = (size1+127)//128, (size2+127)//128
    if len(body) != (RAW_RECORDS + count1 + count2) * RECORD.size:
        raise PairingError('CPR8 payload length mismatch')
    if np is None:
        words, tile1, tile2 = buffers = (bytearray(), bytearray(), bytearray())
        for tag, data in RECORD.iter_unpack(body):
            if tag > 2:
                raise PairingError('Unknown CPR8 record tag')
            buffers[tag].extend(data)
        if len(words) != RAW_BYTES or len(tile1) != count1*128 or len(tile2) != count2*128:
            raise PairingError('Invalid CPR8 record counts')
    else:
        records = np.frombuffer(body, dtype=[('tag','<u8'), ('payload','u1',128)])
        tags, payload = records['tag'], records['payload']
        raw_idx = np.flatnonzero(tags == 0)
        av1_idx = np.flatnonzero(tags == 1)
        av2_idx = np.flatnonzero(tags == 2)
        # Together with the exact body length this excludes every other tag.
        if (len(raw_idx), len(av1_idx), len(av2_idx)) != (RAW_RECORDS, count1, count2):
            raise PairingError('Invalid CPR8 record tags or counts')
        tile1 = payload[av1_idx].tobytes()
        tile2 = payload[av2_idx].tobytes()
    if any(tile1[size1:]) or any(tile2[size2:]):
        raise PairingError('Nonzero CPR8 tile padding')
    try:
        raw = _planar(words) if np is None else _planar_numpy(payload, raw_idx)
    except PairingError as exc:
        raise PairingError('Invalid CPR8 I420 padding') from exc
    return raw, tile1, bytes(tile2[:size2])


class Parser:
    """A discontinuity invalidates both independent reference histories."""

    # Other CPR8 endpoints can restrict the profile set and supply the
    # corresponding tile headers without changing the camera parser globally.
    profiles = PROFILES

    def _packet2(self, tile, index, profile):
        return packet_for_profile(tile, index, profile)

    def __init__(self):
        self.previous = None
        self.profile = None

    def parse(self, payload, completed_ns):
        previous, self.previous = self.previous, None
        view = memoryview(payload).cast('B')
        if not MIN_RESULT_BYTES <= len(view) <= MAX_RESULT_BYTES:
            raise PairingError('CPR8 completion outside DMA bounds')
        body = view[:-FOOTER.size]
        (sensor_id, ticks, hz, flags, first1, last1, magic, version, footer_size,
         size1, size2, first2, last2, raw_bytes, profile) = FOOTER.unpack_from(view, len(body))
        if ((magic, version, footer_size, hz, raw_bytes) !=
                (b'CPR8', 8, FOOTER.size, TICKS, RAW_BYTES) or profile not in self.profiles):
            raise PairingError('Invalid CPR8 footer or incompatible encoder profile')
        if self.profile is not None and self.profile != profile:
            raise PairingError('CPR8 profile changed during capture')
        if flags & ~(AV1_KEY | AV2_KEY):
            raise PairingError(f'CPR8 pattern, abort, error or unknown status {flags:#x}')
        if not size1 or not 0 < size2 <= MAX_AV2_TILE:
            raise PairingError('Invalid CPR8 entropy lengths')
        if last1-first1+1 < size1 or last2-first2+1 < size2:
            raise PairingError('Impossible CPR8 entropy cycle counts')
        key1, key2 = bool(flags & AV1_KEY), bool(flags & AV2_KEY)
        if previous is None:
            if not (key1 and key2):
                raise PairingError('Need both AV1 and AV2 keyframes to start CPR8')
            index1 = index2 = 0
        else:
            prev_id, prev_ticks, prev1, prev2 = previous
            if sensor_id != prev_id+1 or ticks <= prev_ticks:
                raise PairingError(f'CPR8 sensor discontinuity at ID {sensor_id} after {prev_id}')
            index1 = 0 if key1 else prev1+1
            index2 = 0 if key2 else prev2+1
            if index1 >= 120 or index2 >= GOP_LIMIT:
                raise PairingError('CPR8 encoder exceeded its keyframe interval')
        raw, tile1, tile2 = _records(body, size1, size2)
        packet1 = av1_packet(tile1, size1, key1)
        packet2 = self._packet2(tile2, index2, profile)
        ready = monotonic_ns()
        av1 = Encoded(sensor_id, ticks, completed_ns, ready, first1, last1,
                      key1, packet1, size1, index1)
        av2 = Encoded(sensor_id, ticks, completed_ns, ready, first2, last2,
                      key2, packet2, size2, index2)
        self.profile = profile
        self.previous = sensor_id, ticks, index1, index2
        return Picture(sensor_id, ticks, raw, completed_ns, ready, av1, av2, profile)


class Camera(Codec):
    def payload(self, job):
        if ((job.status & 7) != 2 or job.error_code or
                not MIN_RESULT_BYTES <= job.output_bytes <= min(self.capacity, MAX_RESULT_BYTES)):
            raise PairingError(f'Bad cam8 completion {job.status:#x}, error {job.error_code:#x}')
        # Valid only to the next dequeue. Parser returns independent bytes.
        return memoryview(self.output).cast('B')[:job.output_bytes].toreadonly()


def camera(frames, *, device=None):
    """Request one paired result per picture using the existing two-slot ABI."""
    if not 1 <= frames <= 2**32:
        raise ValueError('Specify a positive frame count within the driver tag range')
    if device is None:
        devices = list(Path('/dev').glob('scu200-codec-*'))
        if len(devices) != 1:
            raise RuntimeError(f'Expected one SCU200 codec device. Found {devices}')
        device, = devices
    with Path(device).open('r+b', buffering=0) as handle:
        codec = Camera(handle.fileno())
        if (codec.input_format.to_bytes(4, 'little') != b'cam8'
                or codec.capacity < MIN_RESULT_BYTES or codec.queue_depth != 2):
            raise PairingError('Load the J31 cam8 dual-encoder image on SCU200 Rev B')
        parser = Parser()
        codec.reset()
        requests = queued_results(codec, [dict(size=4, offset=0)], b'cam8', frames,
                                  first_pts=0, start=0, pace_fps=None)
        for tag, _, _, _, _, _, _, completed, job, payload in requests:
            if (job.result_tag, job.result_pts) != (tag, tag):
                raise PairingError('Out-of-order cam8 result')
            yield parser.parse(payload, completed)
