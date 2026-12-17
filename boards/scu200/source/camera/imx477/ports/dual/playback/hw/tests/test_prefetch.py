"""Host-only checks for bounded read-ahead in LPDDR flight replay."""
from contextlib import closing
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from record import prefetched


class ReadAheadTest(unittest.TestCase):
    def test_order_and_short_sources(self):
        for count in (0, 1, 15, 47):
            for depth in (1, 4, 12, 32):
                with self.subTest(count=count, depth=depth):
                    frames = (i for i in range(count))
                    self.assertEqual(list(prefetched(frames, depth)), list(range(count)))

    def test_error_propagation(self):
        def frames():
            yield 1
            raise RuntimeError('source error')

        reader = prefetched(frames(), 4)
        self.assertEqual(next(reader), 1)
        with self.assertRaisesRegex(RuntimeError, 'source error'):
            next(reader)

    def test_cancel_and_close(self):
        seen = []
        def frames():
            try:
                for i in range(100):
                    seen.append(i)
                    yield i
            finally:
                seen.append('closed')

        with closing(prefetched(frames(), 7)) as reader:
            self.assertEqual(next(reader), 0)
            self.assertGreaterEqual(len(seen), 7)
        self.assertEqual(seen[-1], 'closed')
        self.assertLessEqual(len(seen)-1, 8)


if __name__ == '__main__':
    unittest.main()
