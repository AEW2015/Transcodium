import json
import tempfile
import unittest
from pathlib import Path
from paired_acceptance import RAW_BYTES, validate


def records(n=120):
    for i in range(n):
        yield dict(type='pair', sensor_frame_id=i, raw_frame_id=i, av1_frame_id=i,
                   capture_timestamp_ns=i * 33333333, epoch=1, raw_bytes=RAW_BYTES,
                   av1_bytes=100, raw_complete=True, av1_complete=True, decoded=True,
                   width=1920, height=1080, coded_height=1088)
    yield dict(type='summary', capture_drops=0, dma_drops=0, pairing_drops=0,
               raw_overflows=0, preview_drops=3, queue_high_water=2, queue_capacity=8)


class Acceptance(unittest.TestCase):
    def check(self, rows, mode='smoke'):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'evidence.jsonl'
            p.write_text(''.join(json.dumps(r) + '\n' for r in rows))
            return validate(p, mode)

    def test_smoke_passes(self):
        self.assertTrue(self.check(list(records()))['pass'])

    def test_gap_mismatch_and_drop_fail(self):
        rows = list(records())
        rows[50]['sensor_frame_id'] += 1
        rows[-1]['dma_drops'] = 1
        result = self.check(rows)
        self.assertFalse(result['pass'])
        self.assertTrue(any('gap' in e for e in result['errors']))
        self.assertTrue(any('mismatched' in e for e in result['errors']))
        self.assertTrue(any('dma_drops' in e for e in result['errors']))

    def test_raw_and_decode_fail(self):
        rows = list(records())
        rows[1]['raw_bytes'] -= 1
        rows[2]['decoded'] = False
        self.assertFalse(self.check(rows)['pass'])

    def test_long_duration_required(self):
        self.assertFalse(self.check(list(records()), 'long')['pass'])

    def test_sensor_clock_gap_with_contiguous_ids(self):
        rows = list(records(1800))
        for row in rows[900:-1]:
            row['capture_timestamp_ns'] += 33_333_333
        result = self.check(rows, 'minute')
        self.assertGreater(result['fps'], 29.9)
        self.assertFalse(result['pass'])
        self.assertTrue(any('timestamp gap' in error for error in result['errors']))

    def test_missing_summary_fails(self):
        self.assertFalse(self.check(list(records())[:-1])['pass'])


if __name__ == '__main__':
    unittest.main()
