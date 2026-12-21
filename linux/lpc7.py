"""Client for the optional LPC7 split ioctl. Callers own device open and reset."""
from ctypes import addressof, create_string_buffer
from dataclasses import dataclass
import errno
import fcntl
from struct import Struct
from time import monotonic_ns

FRAME = Struct("<QQQQIIII")
PILOT = Struct("<QIIQIIII512s")
FRAME_BYTES = 3_133_440
ENVELOPE_BYTES = 524_288
PILOT_BYTES = 65_536
COMPLETE_AND_FENCED = 3
ABORT = 4


def _iowr(nr, size):
    return (3 << 30) | (size << 16) | (ord("L") << 8) | nr


LPC7_FRAME = _iowr(7, FRAME.size)
LPC7_RESET = (ord("L") << 8) | 8
LPC7_SPLIT = _iowr(11, FRAME.size)
LPC7_PILOT = _iowr(10, PILOT.size)


@dataclass(frozen=True)
class Pilot:
    frame_id: int
    ready_ns: int
    q: int
    tile: bytes


@dataclass(frozen=True)
class Upper:
    frame_id: int
    dma_ns: int
    envelope: bytes
    ioctl_start_ns: int = 0
    ioctl_return_ns: int = 0
    c2h_words: int = 0


def submit(fd, tiled_i420, frame_id, *, split=True):
    """Run one split frame. A second thread may poll read_pilot on the same FD."""
    if len(tiled_i420) != FRAME_BYTES:
        raise ValueError("incorrect tiled input size")
    source = create_string_buffer(tiled_i420, FRAME_BYTES)
    destination = create_string_buffer(ENVELOPE_BYTES)
    request = bytearray(FRAME.pack(addressof(source), addressof(destination),
                                  frame_id, 0, 0, 0, 0, 0))
    start_ns = monotonic_ns()
    fcntl.ioctl(fd, LPC7_SPLIT if split else LPC7_FRAME, request, True)
    return_ns = monotonic_ns()
    _, _, completed_id, dma_ns, status, _, h2c_words, c2h_words = FRAME.unpack(request)
    if completed_id != frame_id or status != 2 or h2c_words != FRAME_BYTES // 4:
        raise ValueError("invalid frame completion")
    return Upper(completed_id, dma_ns, destination.raw, start_ns, return_ns, c2h_words)


def read_pilot(fd, frame_id, *, first_chunk=None):
    """Return one fully fenced pilot, None while pending, or ECANCELED on abort."""
    tile = bytearray()
    snapshot = None
    while True:
        request = bytearray(PILOT.pack(frame_id, len(tile), 512, 0, 0, 0, 0, 0, b""))
        try:
            fcntl.ioctl(fd, LPC7_PILOT, request, True)
        except OSError as exc:
            if exc.errno == errno.EAGAIN and not tile:
                return None
            raise
        observed_id, offset, _, ready_ns, size, flags, q, count, payload = PILOT.unpack(request)
        if flags & ABORT:
            raise OSError(errno.ECANCELED, "pilot transfer aborted")
        if not flags and not tile:
            if observed_id != frame_id or offset or not (
                (count == 0 and not size and not ready_ns) or
                (count == 512 and size % 512 == 0 and 512 <= size < PILOT_BYTES and ready_ns and q in (120,160))):
                raise ValueError("Invalid provisional poll")
            # Smoke and held-control snapshots wait for an independently fenced tile.
            return None
        if (observed_id != frame_id or offset != len(tile) or flags != COMPLETE_AND_FENCED
                or not ready_ns or not 1 <= size <= PILOT_BYTES or q not in (120, 160)
                or not 1 <= count <= min(512, size - len(tile))):
            raise ValueError("invalid pilot completion")
        current_snapshot = (ready_ns, size, q)
        if snapshot is not None and snapshot != current_snapshot:
            raise ValueError("pilot changed during read")
        if snapshot is None and first_chunk is not None:
            first_chunk(monotonic_ns())
        snapshot = current_snapshot
        tile.extend(payload[:count])
        if len(tile) == size:
            return Pilot(frame_id, ready_ns, q, bytes(tile))


def compatible_envelope(upper, pilot):
    """Wrap the two split streams in the legacy format for existing AV1 unpackers."""
    if upper.frame_id != pilot.frame_id or len(upper.envelope) != ENVELOPE_BYTES:
        raise ValueError("split frame identity or buffer size")
    data = upper.envelope
    trailer = Struct("<IIQ")
    magic, used, reserved = trailer.unpack_from(data, ENVELOPE_BYTES - trailer.size)
    if magic != 0x37525043 or reserved or not 64 <= used <= ENVELOPE_BYTES - 16:
        raise ValueError("upper trailer")
    prefix = data[:used - 64]
    footer = data[used - 64:used]
    if (len(prefix) % 136 or Struct("<Q").unpack_from(footer)[0] != pilot.frame_id
            or Struct("<I").unpack_from(footer, 36)[0] != len(pilot.tile)
            or footer[63] != pilot.q or not 1 <= len(pilot.tile) <= PILOT_BYTES):
        raise ValueError("split footer mismatch")
    pilot_records = bytearray()
    for start in range(0, len(pilot.tile), 128):
        pilot_records.extend(b"\x04" + bytes(7))
        pilot_records.extend(pilot.tile[start:start + 128].ljust(128, b"\0"))
    body = prefix + pilot_records + footer
    if len(body) > ENVELOPE_BYTES - trailer.size:
        raise ValueError("legacy envelope capacity")
    return body.ljust(ENVELOPE_BYTES - trailer.size, b"\0") + trailer.pack(magic, len(body), 0)
