"""Exercise scored fixed-mode and unscored legacy frame exports."""
import csv
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from test_compare import fixture, save
from drone_profiles import FIXED, TUNED
from frame_metrics import INFO, PERIOD, export, load


class FrameMetricsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.base = Path(self.tmp)
        self.out = self.base/'pairs.csv'
        self.clip = self.base/'synthetic'
        self.enterContext(patch.dict(INFO, synthetic=dict(frames=30, padded='a'*64, i420='b'*64)))

    def test_scored_event_pilot(self):
        fixture(self.clip, FIXED, 100)
        self.assertEqual(export(self.base, self.out, ['synthetic'], expect_profile=FIXED,
                                require_scores=True), 30)
        with self.out.open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]['profile_id'], '0x80380a80')
        self.assertEqual((rows[0]['av1_mode'], rows[0]['av2_mode']), ('Event', 'Pilot'))
        self.assertEqual((rows[0]['av1_type'], rows[1]['av2_type']), ('key', 'inter'))
        self.assertEqual((rows[0]['av1_vmaf'], rows[1]['av2_vmaf']), ('91', '90'))
        self.assertEqual(rows[0]['interval_ms'], '')
        self.assertEqual(rows[1]['av2_packet_bytes'], '100')
        self.assertEqual(rows[1]['raw_sha256'], f'{1:064x}')

    def test_unscored_and_extended(self):
        fixture(self.clip, TUNED, 100)
        (self.clip/'results.json').unlink()
        data = load(self.clip/'capture.json')
        for rows in data['rows'].values():
            rows[-1]['ticks'] += PERIOD
            rows[0]['vmaf'] = 99   # Never infer quality from a ledger.
        data['extended_periods'] = 1
        save(self.clip/'capture.json', data)
        with self.assertRaisesRegex(ValueError, 'No published scores'):
            export(self.clip, self.out, require_scores=True)
        export(self.clip, self.out)
        with self.out.open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual((rows[0]['av1_mode'], rows[0]['av2_vmaf']), ('', ''))
        self.assertEqual((rows[-1]['sensor_id'], rows[-1]['extended']), ('30', '1'))

    def test_missing_id(self):
        fixture(self.clip, FIXED, 100)
        (self.clip/'results.json').unlink()
        data = load(self.clip/'capture.json')
        for rows in data['rows'].values():
            rows[4]['sensor_id'] = 6
        save(self.clip/'capture.json', data)
        with self.assertRaisesRegex(ValueError, 'Missing or out-of-order ID'):
            export(self.clip, self.out)
        self.assertFalse(self.out.exists())

    def test_mismatched_footer(self):
        fixture(self.clip, FIXED, 100)
        with self.assertRaisesRegex(ValueError, 'profile'):
            export(self.clip, self.out, expect_profile=TUNED)
        data = load(self.clip/'capture.json')
        data['rows']['AV02'][4]['profile'] = TUNED
        save(self.clip/'capture.json', data)
        with self.assertRaisesRegex(ValueError, 'footer'):
            export(self.clip, self.out)
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main()
