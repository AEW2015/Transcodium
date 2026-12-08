"""Replay accepted block coefficient events in mixed-plane tile order."""

from hashlib import file_digest, sha256
from pathlib import Path
from struct import Struct
from subprocess import PIPE, Popen


BLOCK = Struct('<5H')
EVENT = Struct('<4B')
WIDTH, HEIGHT = 1920, 1080
SIZE = (32, 16, 16)


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def read_blocks(path, planes):
    with path.open('rb') as stream:
        while marker := stream.read(BLOCK.size):
            if len(marker) != BLOCK.size:
                raise ValueError('truncated trace marker')
            frame, plane, y, x, count = BLOCK.unpack(marker)
            if plane not in planes or x % SIZE[plane] or y % SIZE[plane] or not count:
                raise ValueError('invalid transform block')
            events = stream.read(EVENT.size * count)
            if len(events) != EVENT.size * count:
                raise ValueError('truncated event payload')
            yield (frame, plane, y, x), events


def write_tile_events(output, blocks, frame, tile):
    history = {}
    count = 0
    tile_width = WIDTH // 2
    for sb_y in range(0, HEIGHT, 64):
        for sb_x in range(tile * tile_width, (tile + 1) * tile_width, 64):
            for quadrant in range(4):
                row = sb_y + (quadrant // 2) * 32
                column = sb_x + (quadrant % 2) * 32
                for plane, size in enumerate(SIZE):
                    scale = 32 // size
                    y, x = row // scale, column // scale
                    body = blocks[frame, plane, y, x]
                    if body[0] != 7:
                        raise ValueError('missing transform-block skip event')
                    left = history[plane, y, x - size] if x > tile * tile_width // scale else (0, 0)
                    above = history[plane, y - size, x] if y else (0, 0)
                    # AV1 zeros the context entries below a clipped block.
                    # Both neighbors contribute one entry per visible 4x4 unit.
                    left_units = min(size, HEIGHT // scale - y) // 4
                    dc_sign_sum = left[0] * left_units + above[0] * (size // 4)
                    dc_context = 2 if dc_sign_sum > 0 else int(dc_sign_sum < 0)
                    skip_context = 0 if plane == 0 else 7 + left[1] + above[1]
                    dc_sign, nonzero = 0, 0
                    for index, (kind, context, value, alphabet) in enumerate(EVENT.iter_unpack(body)):
                        if kind == 7:
                            if index != 0 or alphabet != 2 or value > 1:
                                raise ValueError('invalid transform-block skip event')
                            context = skip_context
                            nonzero = 1 - value
                        elif not nonzero:
                            raise ValueError('skipped block has further coefficient events')
                        elif kind == 5:
                            if dc_sign:
                                raise ValueError('duplicate DC sign event')
                            context = dc_context
                            dc_sign = -1 if value else 1
                        print('S', kind, int(size == 32), int(plane != 0), context, value, alphabet, file=output)
                        count += 1
                    history[plane, y, x] = (dc_sign, nonzero)
    if len(history) != 3060:
        raise ValueError('unexpected tile block count')
    return count


def replay_tile(oracle, qindex, event_file):
    result = None
    with Popen([oracle, 'events', str(qindex), '1', event_file], text=True, stdout=PIPE) as child:
        for line in child.stdout:
            if line.startswith('D '):
                _, length, hex_bytes = line.strip().split()
                payload = bytes.fromhex(hex_bytes)
                if result is not None or len(payload) != int(length):
                    raise ValueError('invalid tile payload from libaom')
                result = {'payload_bytes': len(payload), 'payload_sha256': sha256(payload).hexdigest()}
        if child.wait() != 0 or result is None:
            raise ValueError('libaom tile replay failed')
    return result


def measure_payload(traces, qindex, frames, oracle, scratch):
    blocks = {}
    for path, planes in zip(traces, ({0}, {1, 2}), strict=True):
        for key, events in read_blocks(path, planes):
            if key in blocks:
                raise ValueError('duplicate block in coefficient trace')
            blocks[key] = events
    if {key[0] for key in blocks} != set(range(frames)) or len(blocks) != frames * 6120:
        raise ValueError('unexpected number of closed-loop blocks')
    results = []
    frame_maximum = 0
    tile_maximum = 0
    event_file = Path(scratch) / 'tile.events'
    for frame in range(frames):
        tiles = []
        for tile in range(2):
            with event_file.open('w') as stream:
                event_count = write_tile_events(stream, blocks, frame, tile)
            report = replay_tile(oracle, qindex, event_file)
            tile_maximum = max(tile_maximum, report['payload_bytes'])
            tiles.append({'tile': tile, 'coefficient_events': event_count, **report})
        frame_bytes = sum(tile['payload_bytes'] for tile in tiles)
        frame_maximum = max(frame_maximum, frame_bytes)
        results.append({'frame': frame, 'frame_coefficient_bytes': frame_bytes, 'tiles': tiles})
    event_file.unlink()
    return {'rtl_events_sha256': {f'tx{size}': digest(path) for size, path in zip((32, 16), traces, strict=True)},
            'maximum_tile_coefficient_bytes': tile_maximum, 'maximum_frame_coefficient_bytes': frame_maximum,
            'tile_byte_headroom_before_other_syntax': 32768 - tile_maximum,
            'frame_byte_headroom_before_other_syntax': 65536 - frame_maximum, 'tile_results': results}
