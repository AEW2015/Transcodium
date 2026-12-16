"""Deterministic dual monitor checks without a camera, decoder or CLI."""
from concurrent.futures import Future
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
import dual_monitor as monitor


class _Pool:
    """Control both score futures independently to exercise a slow worker."""
    def __init__(self):
        self.submitted = []
        self.waiting = []
        self.hold = False

    def submit(self, fn, binary, rows, left, count):
        self.submitted.append(([r[0] for r in rows], left, count))
        result = [(sid, value) for sid, _, value in rows[left:left+count]]
        job = Future()
        if self.hold:
            self.waiting.append((job, result))
        else:
            job.set_result(result)
        return job


def fake(sid):
    item = dict(sensor_id=sid, ticks=100+sid, key=True)
    return SimpleNamespace(raw=bytes(monitor.RAW_BYTES), av1=SimpleNamespace(**item),
                           av2=SimpleNamespace(**item), **item)


class DualMonitorTests(unittest.TestCase):
    def test_full_windows_include_the_first_key_and_keep_later_peaks(self):
        peaks = monitor._Peaks()
        sizes = [60000] + [1000]*35 + [8000]*30 + [1000]*45
        for end, size in enumerate(sizes, 1):
            peaks.observe(size)
            self.assertEqual(peaks.peak_packet_bytes, 60000)
            windows = [sum(sizes[i:i+30]) for i in range(end-29)]
            self.assertEqual(peaks.peak_30_mbps, 8*max(windows)/1e6 if windows else None)

    def test_score_context(self):
        for n in (1, 2, 6, 7, 12, 13, 43):
            scores, pool = [], _Pool()
            q = monitor._Quality(pool, None, 6, lambda *row: scores.append(row))
            for i in range(n):
                q.observe(SimpleNamespace(sensor_id=i, raw=None), (i, 100-i), False)
            q.finish()
            self.assertEqual(scores, [(i, i, 100-i) for i in range(n)])
            self.assertEqual(pool.submitted[::2], pool.submitted[1::2])
            for ids, left, count in pool.submitted:
                a = ids[left]
                self.assertEqual(ids, list(range(max(0,a-1), min(n,a+count+1))))
            mean = (n-1+max(0,n-30))/2
            self.assertEqual(q.values(n-1)['vmaf'], (mean, 100-mean))
            self.assertEqual(q.values(n-1)['lag'], 0)

    def test_skip_both_when_only_one_score_is_ready(self):
        pool = _Pool()
        pool.hold = True
        q = monitor._Quality(pool, None, 2, None)
        for i in range(3):
            q.observe(SimpleNamespace(sensor_id=i, raw=None), (i, 100-i), False)
        job, result = pool.waiting[0]
        job.set_result(result)
        for i in (3, 4):
            q.observe(SimpleNamespace(sensor_id=i, raw=None), (i, 100-i), False)
        self.assertEqual(q.values(4)['vmaf'], (None, None))
        self.assertTrue(q.values(4)['sampled'])
        job, result = pool.waiting[1]
        job.set_result(result)
        pool.hold = False
        q.finish()
        self.assertEqual((q.count, q.skipped), (3, 2))
        self.assertEqual(q.values(4)['vmaf'], (5/3, 295/3))

    def test_reject_misaligned_first_pair(self):
        with (patch.object(monitor, 'decoder'), patch.object(monitor, 'ffmpeg'),
              patch.object(monitor, 'metric_binary')):
            p = fake(123)
            p.av1.sensor_id += 1
            with self.assertRaisesRegex(ValueError, 'Unmatched'):
                monitor.run([p], None)
            p = fake(123)
            p.av2.key = False
            with self.assertRaisesRegex(ValueError, 'start on a key'):
                monitor.run([p], None)
            self.assertEqual(monitor.run([], None), {'frames': 0})


if __name__ == '__main__':
    unittest.main()
