"""Exercise the live monitor offline on a paired RTL test directory.

Use the SCU200 Camera Python kernel and supply the directory containing
frame-0.cpr6, frame-0.tile, ... and rtl.i420. No device file is opened.
"""
import argparse
from collections import deque
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_paired_monitor
import live_cam3
import paired_monitor
from paired_timeline import timeline


def check(source):
    count = len(list(source.glob('frame-*.cpr6')))
    if count < 2:
        raise ValueError('Expected at least two simulated CPR6 completions')

    class Replay:
        input_format = int.from_bytes(b'cam6', 'little')
        capacity = 4 << 20
        queue_depth = 2

        def __init__(self, descriptor):
            self.ready = deque()

        def reset(self):
            self.ready.clear()

        def enqueue(self, packet, tag, pts):
            if packet != b'cam6' or tag != pts or len(self.ready) >= self.queue_depth:
                raise ValueError('Wrong camera command or queue sequence')
            self.ready.append(tag)
            return True

        def reap(self):
            index = self.ready.popleft()
            wire = (source/f'frame-{index}.cpr6').read_bytes()
            # In a real completion bit 0 of the CPR6 footer flags also
            # arrives as the key flag in the driver's queue entry.
            job = SimpleNamespace(result_tag=index, result_pts=index, flags=wire[-64+20] & 1)
            return 0, 0, job, wire

    with TemporaryDirectory() as tmp, patch.object(live_cam3, 'Codec', Replay):
        device = Path(tmp) / 'mock'
        device.touch()
        output = Path(tmp) / 'capture'
        previews = []
        def receive(jpeg, stats):
            if not jpeg.startswith(b'\xff\xd8'):
                raise ValueError('No preview JPEG')
            previews.append(stats['frame_id'])
        summary, rows = paired_monitor.capture_live(
            device, output, receive, frames=count, save_raw=True, required_format='cam6')
        if summary['camera_format'] != 'cam6' or previews != [row.sensor_id for row in rows]:
            raise ValueError('Missing or out-of-order preview')
        if (check_paired_monitor.file_hash(output/'reference.i420')
                != check_paired_monitor.file_hash(source/'rtl.i420')):
            raise ValueError('I420 conversion differs from the encoder input')
        with (output/'camera-fpga-av1.ivf').open('rb') as ivf:
            ivf.read(live_cam3.IVF_HEADER.size)
            for i in range(count):
                length, _ = live_cam3.IVF_FRAME.unpack(ivf.read(live_cam3.IVF_FRAME.size))
                if not ivf.read(length).endswith((source/f'frame-{i}.tile').read_bytes()):
                    raise ValueError(f'Tile {i} differs from the encoder output')
        timeline(rows, paired_monitor.metrics, save_to=output)
        if not (output/'timeline.html').is_file():
            raise ValueError('Missing sensor timeline')
        return check_paired_monitor.check(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    result = check(parser.parse_args().source)
    print(json.dumps(result, indent=2))
    sys.exit(0 if result['passed'] else 1)
