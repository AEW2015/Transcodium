import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import live_cam3


# The headless live path asks FFmpeg for framecrc records with sequential
# decoder timestamps. The recorder preserves sensor ticks in the saved IVF.
FAKE_DECODER = """
import struct
import sys

source = sys.stdin.buffer
if len(source.read(32)) != 32:
    sys.exit(2)
print('#tb 0: 1/30')
while header := source.read(12):
    size, pts = struct.unpack('<IQ', header)
    if len(source.read(size)) != size:
        sys.exit(2)
    print(f'0, {pts}, {pts}, 1, {1920*1080*3//2}, 0x00000000', flush=True)
"""


class LiveCam3Test(unittest.TestCase):
    def test_capture_drains_and_records_sensor_clock(self):
        self.check_capture(b'cam3', b'CPR3', 3, raw_first=False)

    def test_cam5_records_raw_first_pair(self):
        self.check_capture(b'cam5', b'CPR5', 5, raw_first=True, save_raw=True)

    def test_cam5_hashes_padded_payload_without_saving_raw(self):
        self.check_capture(b'cam5', b'CPR5', 5, raw_first=True, raw_sha256=True)

    def test_cam6_guard_stops_before_any_cam5_request(self):
        actual_popen = subprocess.Popen
        def fake_popen(command, **kwargs):
            return actual_popen([sys.executable, '-u', '-c', FAKE_DECODER], **kwargs)

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(live_cam3.subprocess, 'Popen', fake_popen), \
                patch.object(live_cam3, 'Codec') as codec, \
                patch.object(live_cam3, 'submit_frames') as submit:
            device = Path(tmp) / 'device'
            device.touch()
            codec.return_value.input_format = int.from_bytes(b'cam5', 'little')
            self.assertEqual(live_cam3.camera_format(device), 'cam5')
            with self.assertRaisesRegex(RuntimeError, 'Required cam6.*cam5'):
                live_cam3.live(device, Path(tmp)/'out', frames=2, required_format='cam6')
            submit.assert_not_called()
            codec.return_value.reset.assert_not_called()

    def check_capture(self, request, magic, version, *, raw_first, save_raw=False, **options):
        actual_popen = subprocess.Popen
        packets = (b'first', b'second')
        raw_frames = tuple(bytes([n]) * live_cam3.FRAME_BYTES for n in (0x10, 0x80))
        timestamps = (1000, 6251000)

        def fake_popen(command, **kwargs):
            self.assertEqual(command[-5:-3], ['-f', 'framecrc'])
            return actual_popen([sys.executable, '-u', '-c', FAKE_DECODER], **kwargs)

        class FakeCodec:
            input_format = int.from_bytes(request, 'little')
            capacity = live_cam3.FRAME_BYTES + 1024

            def __init__(self, fd):
                pass

        def submit(codec, count, source, callback, *, camera_request):
            self.assertEqual(camera_request, request)
            for n in range(count):
                raw, packet = raw_frames[n], packets[n]
                footer = struct.pack('<QQI12s4sHHIIHHH10s', n+17, timestamps[n], 187500000,
                                     bytes(12), magic, version, 64, len(packet), len(raw),
                                     1920, 1080, 1088, bytes(10))
                payload = raw + packet if raw_first else packet + raw
                callback(n, n / 30, payload + footer)

        with tempfile.TemporaryDirectory() as tmp:
            device = Path(tmp) / 'device'
            device.touch()
            output = Path(tmp) / 'out'
            with patch.object(live_cam3.subprocess, 'Popen', fake_popen), \
                 patch.object(live_cam3, 'Codec', FakeCodec), \
                 patch.object(live_cam3, 'submit_frames', submit):
                result = live_cam3.live(device, output, frames=2, save_raw=save_raw, **options)
            self.assertEqual(result['camera_format'], request.decode())
            self.assertEqual(result['captured_frames'], 2)
            self.assertEqual(result['counters']['decoded'], 2)
            rows = [json.loads(line) for line in result['evidence_path'].read_text().splitlines()]
            for key in ('sensor_frame_id', 'raw_frame_id', 'av1_frame_id'):
                self.assertEqual([row[key] for row in rows[:-1]], [17, 18])
            self.assertIsNone(rows[-1]['dma_drops'])
            self.assertNotIn('raw_sha256', rows[-1])
            for row, raw in zip(rows[:-1], raw_frames, strict=True):
                if options.get('raw_sha256'):
                    self.assertEqual(row['raw_sha256'], hashlib.sha256(raw).hexdigest())
                else:
                    self.assertNotIn('raw_sha256', row)
            reference = output / 'reference.i420'
            if save_raw:
                self.assertEqual(reference.read_bytes(), b''.join(raw_frames))
            else:
                self.assertFalse(reference.exists())
            manifest = json.loads((output / 'manifest.json').read_text())
            self.assertEqual(manifest['time_base'], [1, 187500000])
            self.assertEqual([f['pts'] for f in manifest['frames']], [0, 6250000])
            with result['av1_path'].open('rb') as recording:
                header = live_cam3.IVF_HEADER.unpack(recording.read(32))
                self.assertEqual(header[6:9], (187500000, 1, 2))
                for pts, packet in zip((0, 6250000), packets):
                    self.assertEqual(live_cam3.IVF_FRAME.unpack(recording.read(12)), (len(packet), pts))
                    self.assertEqual(recording.read(len(packet)), packet)
                self.assertEqual(recording.read(), b'')


if __name__ == '__main__':
    unittest.main()
