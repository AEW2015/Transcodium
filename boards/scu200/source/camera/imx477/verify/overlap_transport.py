"""Record all native AV1 packets and validate the paired PCIe transport at acquisition."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'host'))
from capture import Codec
from camera_quality_capture import submit_frames
from paired_frames import PairRecorder, Pairer, parse_cpr5


def acquire(device, output, frame_count):
    if frame_count < 2:
        raise ValueError('capture requires at least two frames')
    recorder = PairRecorder(output, 1920, 1088)
    pairer = Pairer()
    result = dict(capture_drops=0, dma_drops=None, pairing_drops=0, raw_overflows=None,
                  preview_drops=0, queue_high_water=0, queue_capacity=1)
    elapsed_first = elapsed_last = None
    previous = None
    av1_bytes = 0

    with (output / 'transport.jsonl').open('w', buffering=65536) as log:
        def completed(_, elapsed, payload):
            nonlocal elapsed_first, elapsed_last, previous, av1_bytes
            for item in parse_cpr5(payload, 0):
                pair = pairer.push(item)
            raw = pair.raw
            if previous is not None:
                result['capture_drops'] += max(0, raw.frame_id - previous - 1)
            previous = raw.frame_id
            elapsed_first = elapsed if elapsed_first is None else elapsed_first
            elapsed_last = elapsed
            av1_bytes += len(pair.av1.payload)
            recorder.write(pair)
            print(json.dumps(dict(type='pair', sensor_frame_id=raw.frame_id, raw_frame_id=raw.frame_id,
                                  av1_frame_id=pair.av1.frame_id, epoch=raw.epoch,
                                  capture_timestamp_ns=raw.timestamp * 1_000_000_000 // raw.timestamp_hz,
                                  raw_bytes=len(raw.payload), av1_bytes=len(pair.av1.payload),
                                  raw_complete=True, av1_complete=True,
                                  width=raw.width, height=raw.visible_height, coded_height=raw.coded_height)),
                  file=log)
            if len(recorder.frames) % 900 == 0:
                log.flush()
                print(f'{len(recorder.frames)} complete pairs, {result["capture_drops"]} missing sensor IDs', flush=True)
        try:
            with open(device, 'r+b', buffering=0) as fd:
                codec = Codec(fd.fileno())
                if codec.input_format != int.from_bytes(b'cam5', 'little'):
                    raise RuntimeError('Expected the Q80 cam5 image')
                submit_frames(codec, frame_count, None, completed, camera_request=b'cam5')
                pairer.finish()
        finally:
            print(json.dumps(dict(type='summary', **result)), file=log)
            recorder.close(result)
    count = len(recorder.frames)
    stats = dict(pairs=count, wall_time_s=elapsed_last-elapsed_first,
                 wall_fps=(count-1)/(elapsed_last-elapsed_first), av1_bytes=av1_bytes, **result)
    (output / 'transport.json').write_text(json.dumps(stats, indent=2) + '\n')
    print(json.dumps(stats), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('device', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('frames', type=int)
    args = parser.parse_args()
    acquire(args.device, args.output, args.frames)
