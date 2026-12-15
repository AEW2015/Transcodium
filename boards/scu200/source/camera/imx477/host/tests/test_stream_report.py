"""Packet checks for the live on-chip encoder notebook."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stream_report import PACK, inspect_stream, _compare_packets


class StreamReport(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name)
        self.movie = self.folder / 'sample.ivf'

    def encode(self, tiles):
        frames = []
        with self.movie.open('wb') as stream:
            stream.write(PACK['ivf_header'](len(tiles)))
            for i, (key, size) in enumerate(tiles):
                pts = i * 6250000
                header = PACK['frame_header'](pts, size, key=key)
                stream.write(header + bytes(size))
                frames.append(dict(pts=pts, av1_packet_bytes=len(header)-12+size))
        (self.folder/'manifest.json').write_text(json.dumps(dict(frames=frames, av1_path=self.movie.name)))
        (self.folder/'live.json').write_text(json.dumps(dict(camera_format='cam6', frames=len(tiles))))

    def test_cadence_and_native_rate(self):
        self.encode([(True, 500)] + [(False, 200)]*29 + [(True, 600), (False, 32768), (True, 450)])
        data = inspect_stream(self.folder)
        self.assertEqual(data['key_indices'], [0, 30, 32])
        self.assertEqual(data['inter_frames'], 30)
        native = self.movie.stat().st_size - 32 - 33*12
        self.assertEqual(data['native_bytes'], native)
        self.assertAlmostEqual(data['mbps_at_30fps'], native*240/33/1e6)

    def test_adaptive_refresh_limit(self):
        self.encode([(True, 500)] + [(False, 100)]*119 + [(True, 550)])
        with self.assertRaisesRegex(ValueError, 'Missing keyframe at pair 31'):
            inspect_stream(self.folder)
        self.assertEqual(inspect_stream(self.folder, adaptive=True)['key_indices'], [0, 120])
        self.encode([(True, 500)] + [(False, 100)]*120)
        with self.assertRaisesRegex(ValueError, 'Missing keyframe at pair 121'):
            inspect_stream(self.folder, adaptive=True)

    def test_missing_keys(self):
        for tiles in ([(False, 100)], [(True, 200), (False, 32768), (False, 99)],
                      [(True, 200)] + [(False, 99)]*30):
            self.encode(tiles)
            with self.assertRaisesRegex(ValueError, 'Missing keyframe'):
                inspect_stream(self.folder)

    def test_packet_comparison_ignores_only_container(self):
        self.encode([(True, 100), (False, 55)])
        model = self.movie.with_name('model.ivf')
        data = bytearray(self.movie.read_bytes())
        data[36] ^= 1
        model.write_bytes(data)
        _compare_packets(self.movie, model, 2)
        data[-1] ^= 1
        model.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'pair 2'):
            _compare_packets(self.movie, model, 2)
