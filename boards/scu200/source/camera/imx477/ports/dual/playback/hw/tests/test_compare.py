"""Synthetic CPR8 ledgers. These tiny packets only exercise comparison checks."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare
from av2_benchmark import FILE, FRAME
import score


def save(path, data):
    path.write_text(json.dumps(data))


def fixture(folder, profile, size):
    info = compare.INFO['synthetic']
    n = info['frames']
    folder.mkdir(parents=True)
    meta = dict(format='CPR8', source=compare.SOURCE, profile=profile, full_clip=True,
                scene='synthetic', count=n, verified_frames=n, clock_hz=compare.TICKS,
                start_fps=30, max_period_ms=1000/30, extended_periods=0,
                supplied_image_sha256=f'{profile:064x}',
                transport=dict(frames=n, elapsed_s=n/30, fps=30, input_bytes=n*4_147_200,
                               output_bytes=n*3_400_000),
                enqueue_to_reap_ms=compare.latency([51.0]*n))
    capture = dict(meta, rows={})
    report = dict(meta)
    for codec in compare.CODECS:
        rows = []
        scores = []
        (folder/codec).mkdir()
        ivf = folder/f'{codec}.ivf'
        with ivf.open('wb') as f:
            f.write(FILE.pack(b'DKIF', 0, FILE.size, codec.encode(), 1920, 1088, 30, 1, n, 0))
            for i in range(n):
                payload = (score.KEY_HEADER[codec] if i == 0 else b'').ljust(size, b'a')
                f.write(FRAME.pack(len(payload), i) + payload)
                rows.append(dict(sensor_id=i+1, profile=profile, key=i == 0, ticks=i*compare.PERIOD,
                                 raw_sha256=f'{i:064x}', packet_sha256=sha256(payload).hexdigest(),
                                 packet_bytes=size, first_cycles=100, last_cycles=1000,
                                 dma_result_bytes=3_400_000, enqueue_to_reap_ms=51.0))
                scores.append(dict(frameNum=i, metrics={'vmaf': 90 if i % 2 else 91}))
        path = folder/codec/'scores.json'
        save(path, dict(version='synthetic', frames=scores))
        capture['rows'][codec] = rows
        stats = score._inspect(ivf, codec, rows, n)
        capture[codec] = {k: stats[k] for k in ('mbps_at_30fps', 'keyframes')}
        report[codec] = dict(stats, **score._quality(path, n), scene='synthetic', source=compare.SOURCE,
                             decoder_sha256='c'*64, decoded_visible_sha256='d'*64, color='limited',
                             reference_sha256=info['padded'], visible_sha256=info['i420'])
    save(folder/'capture.json', capture)
    save(folder/'results.json', report)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.before = Path(tmp.name)/'before'
        self.after = Path(tmp.name)/'after'
        self.folder = self.after/'synthetic'
        self.enterContext(patch.dict(compare.INFO, synthetic=dict(frames=30, padded='a'*64, i420='b'*64)))
        fixture(self.before/'synthetic', compare.BASELINE, 100)
        fixture(self.folder, compare.TUNED, 75)

    def run_comparison(self):
        return compare.compare(self.before, self.after, ['synthetic'])

    def test_rates_and_threshold(self):
        row = self.run_comparison()[-1]
        self.assertEqual(row['clip'], 'all')
        self.assertEqual(row['delta_pct'], -25)
        self.assertEqual(row['delta_peak_pct'], -25)
        self.assertEqual(row['pct_above_90'], 50)
        self.assertEqual(row['keyframes'], 1)

    def test_distinct_images_and_clips(self):
        with self.assertRaisesRegex(ValueError, 'Expected full hardware profile'):
            compare.compare(self.before, self.before, ['synthetic'])
        with self.assertRaisesRegex(ValueError, 'distinct clips'):
            compare.compare(self.before, self.after, ['synthetic']*2)

    def test_corrupt_footer_ledger(self):
        path = self.folder/'capture.json'
        original = path.read_text()
        for field, wrong, message in [('profile', compare.BASELINE, 'footer'), ('sensor_id', 12, 'footer'),
                                      ('packet_sha256', 'a'*64, 'Bad AV01 packet'),
                                      ('raw_sha256', 'e'*64, 'Input mismatch'), ('ticks', 0, 'Invalid timing')]:
            with self.subTest(field=field):
                capture = json.loads(original)
                for rows in capture['rows'].values():
                    rows[3][field] = wrong
                save(path, capture)
                with self.assertRaisesRegex(ValueError, message):
                    self.run_comparison()

    def test_missing_vmaf_frame(self):
        path = self.folder/'AV02/scores.json'
        data = compare.load(path)
        data['frames'].pop()
        save(path, data)
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            self.run_comparison()

    def test_wrong_decoder(self):
        path = self.folder/'results.json'
        data = compare.load(path)
        data['AV01']['decoder_sha256'] = 'f'*64
        save(path, data)
        with self.assertRaisesRegex(ValueError, 'Changed decode'):
            self.run_comparison()

    def test_cross_flight_peak_and_latency(self):
        rows = []
        for clip, n in [('first', 30), ('second', 60)]:
            for i in range(n):
                large = i >= 15 if clip == 'first' else i < 15
                rows.append(dict(clip=clip, sensor_id=i+1, ticks=i*compare.PERIOD, key=i == 0,
                                 packet_bytes=100 if large else 10, vmaf=80 if clip == 'first' else 95,
                                 first_cycles=50, last_cycles=100, enqueue_to_reap_ms=n))
        result = compare.metrics(rows)
        self.assertAlmostEqual(result['peak_1s_mbps'], 15*(100+10)*8e-6)
        self.assertEqual(result['mean_vmaf'], 90)
        self.assertEqual(result['enqueue_to_reap_p50_ms'], 60)
        self.assertEqual(result['fpga_fps'], 30)


if __name__ == '__main__':
    unittest.main()
