import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_four_stream_receipt import verify


class ReceiptTests(unittest.TestCase):
    def rows(self):
        return [dict(stream=s, frame=n, completed_ns=n * 1000 + s, release_to_reap_ms=50)
                for n in range(9000) for s in range(4)]

    def test_valid_picture_portion(self):
        result = verify(self.rows())
        self.assertTrue(result['picture_checks_pass'])
        self.assertTrue(result['not_checked'])

    def test_missing_duplicate_reorder_and_deadline(self):
        for mutate in ('missing', 'duplicate', 'reorder', 'deadline'):
            rows = self.rows()
            if mutate == 'missing':
                del rows[40]
            elif mutate == 'duplicate':
                rows[40]['frame'] = rows[36]['frame']
            elif mutate == 'reorder':
                rows[40]['frame'], rows[44]['frame'] = rows[44]['frame'], rows[40]['frame']
            else:
                rows[40]['release_to_reap_ms'] = 100.001
            with self.subTest(mutate=mutate):
                self.assertFalse(verify(rows)['picture_checks_pass'])

    def test_missing_and_nonfinite_telemetry(self):
        rows = self.rows()
        rows[0]['release_to_reap_ms'] = float('nan')
        self.assertFalse(verify(rows)['picture_checks_pass'])
        self.assertFalse(verify([])['picture_checks_pass'])


if __name__ == '__main__':
    unittest.main()
