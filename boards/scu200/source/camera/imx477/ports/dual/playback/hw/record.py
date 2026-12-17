#!/usr/bin/env python3
"""Play a complete clip via two LPDDR5 slots and archive verified AV1/AV2 packets."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, closing
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import sys
from time import monotonic_ns

HERE = Path(__file__).resolve().parent
CAMERA = HERE.parents[3]
sys.path[:0] = [str(CAMERA/'host'), str(CAMERA.parents[1]/'host')]
from av2_benchmark import FILE, FRAME, TICKS, file_hash, latency, require
import av2_packet
from cam8 import Parser
from drone_profiles import PROFILES
from media import FRAME_COUNTS, SOURCE, iter_pairs
from transport.replay import replay

CODECS = ('AV01', 'AV02')
PERIOD = TICKS // 30


class ReplayParser(Parser):
    profiles = tuple(PROFILES)

    def _packet2(self, tile, index, profile):
        return av2_packet.packet(tile, index, ac=True, motion=True, adaptive=True, key_qindex=128)


class Recorder:
    def __init__(self, folder, count, stack, expect_profile=None):
        self.parser = ReplayParser()
        if expect_profile is not None:
            require(expect_profile in PROFILES, 'Unsupported replay profile')
            self.parser.profiles = (expect_profile,)
        self.count = count
        self.ticks = []
        self.wall = []
        self.rows = {key: [] for key in CODECS}
        self.writers = {}
        for codec in CODECS:
            stream = stack.enter_context((folder/f'{codec}.ivf').open('xb'))
            stream.write(FILE.pack(b'DKIF', 0, FILE.size, codec.encode(), 1920, 1088, 30, 1, count, 0))
            self.writers[codec] = stream

    def __call__(self, index, reference, packet, latency_ms):
        pic = self.parser.parse(packet, monotonic_ns())
        require(index == len(self.ticks) < self.count and pic.sensor_id == index+1,
                f'Unexpected frame ID at {index}')
        require(not index or pic.ticks-self.ticks[-1] >= PERIOD, 'Unexpected FPGA cadence')
        require(pic.raw == reference, f'LPDDR replay raw mismatch at {index}')
        self.ticks.append(pic.ticks)
        self.wall.append(latency_ms)
        digest = sha256(reference).hexdigest()
        for codec, tile in zip(CODECS, (pic.av1, pic.av2), strict=True):
            out = self.writers[codec]
            out.write(FRAME.pack(len(tile.packet), index))
            out.write(tile.packet)
            self.rows[codec].append(dict(sensor_id=pic.sensor_id, ticks=pic.ticks,
                profile=pic.profile, first_cycles=tile.first_cycles, last_cycles=tile.last_cycles,
                enqueue_to_reap_ms=latency_ms, dma_result_bytes=len(packet),
                key=tile.key, packet_bytes=len(tile.packet), tile_bytes=tile.tile_bytes,
                packet_sha256=sha256(tile.packet).hexdigest(), raw_sha256=digest))
        if (index+1) % 150 == 0 or index+1 == self.count:
            rates = [sum(r['packet_bytes'] for r in rows)*240e-6/(index+1)
                     for rows in self.rows.values()]
            print(f"{index+1}/{self.count}  AV1 {rates[0]:.3f}  AV2 {rates[1]:.3f} Mb/s", flush=True)

    def summary(self):
        require(len(self.ticks) == self.count, 'Incomplete replay')
        gaps = [b-a for a, b in zip(self.ticks, self.ticks[1:])]
        return dict(verified_frames=self.count,
                    start_fps=TICKS*len(gaps)/sum(gaps) if gaps else None,
                    extended_periods=sum(delta > PERIOD for delta in gaps),
                    max_period_ms=max(gaps)*1000/TICKS if gaps else None,
                    enqueue_to_reap_ms=latency(self.wall),
                    **{codec: dict(
                        mbps_at_30fps=sum(r['packet_bytes'] for r in rows)*240e-6/self.count,
                        keyframes=sum(r['key'] for r in rows),
                        first_pixel_to_first_tile_byte_ms=latency(r['first_cycles']*1000/TICKS for r in rows),
                        first_pixel_to_last_tile_byte_ms=latency(r['last_cycles']*1000/TICKS for r in rows))
                       for codec, rows in self.rows.items()})


def prefetched(source, depth):
    """Read ahead on the host before queue reset. No extra LPDDR slots."""
    require(1 <= depth <= 32, 'Choose 1 to 32 pairs for host prefetch')
    end = object()
    with closing(source), ThreadPoolExecutor(max_workers=1) as reader:
        pending = deque(reader.submit(next, source, end) for _ in range(depth))
        try:
            # Pay the initial preparation time before the first timed DMA.
            wait(pending)
            while pending:
                pair = pending.popleft().result()
                if pair is end:
                    return
                pending.append(reader.submit(next, source, end))
                yield pair
        finally:
            for future in pending:
                future.cancel()


def record(clip, folder, *, directory=SOURCE, device=None, image=None, frames=None,
           expect_profile=None, prefetch=0):
    count = FRAME_COUNTS[clip] if frames is None else frames
    require(1 <= count <= FRAME_COUNTS[clip], 'Invalid frame count')
    require(0 <= prefetch <= 32, 'Choose a host prefetch depth from 0 to 32')
    digest = file_hash(image) if image else None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        writer = Recorder(folder, count, stack, expect_profile)
        source = iter_pairs(clip, directory=directory)
        if prefetch:
            source = prefetched(source, min(prefetch, count))
        stack.callback(source.close)
        frames_in = source if count == FRAME_COUNTS[clip] else islice(source, count)
        stats = replay(frames_in, writer, device=device)
        require(stats['frames'] == count, 'Wrong completion count')
    report = dict(format='CPR8', source='SCU200 yuy8 LPDDR5 replay', scene=clip, count=count,
                  full_clip=count == FRAME_COUNTS[clip], profile=writer.parser.profile,
                  clock_hz=TICKS, host_prefetch_pairs=min(prefetch, count),
                  supplied_image_sha256=digest, transport=stats,
                  **writer.summary())
    (folder/'capture.json').write_text(json.dumps(dict(**report, rows=writer.rows), indent=2)+'\n')
    print(json.dumps(report, indent=2), flush=True)
    return report


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('clip', choices=FRAME_COUNTS)
    p.add_argument('out', type=Path, help='a new directory for both IVF streams and capture.json')
    p.add_argument('--directory', type=Path, default=SOURCE)
    p.add_argument('--device', type=Path)
    p.add_argument('--image', type=Path, help='PDI used for this run, for provenance')
    p.add_argument('--frames', type=int, help='test a prefix instead of the full clip')
    p.add_argument('--prefetch', type=int, default=0,
                   help='Optional host lookahead in pairs, 0 to 32. Each pair uses about 7 MiB.')
    p.add_argument('--expect-profile', type=lambda s: int(s, 0), choices=PROFILES,
                   metavar='ID', help='Require the programmed CPR8 ID (' + ', '.join(map(hex, PROFILES)) + ')')
    args = p.parse_args()
    record(args.clip, args.out, directory=args.directory, device=args.device,
           image=args.image, frames=args.frames, expect_profile=args.expect_profile, prefetch=args.prefetch)
