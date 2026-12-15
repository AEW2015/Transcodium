"""Offline unit tests for live rate, VMAF timing, and overload behavior."""
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
from av2_monitor import Quality, Rate, TICKS


class BatchPool:
    def __init__(self, hold=False):
        self.intervals = []
        self.waiting = []
        self.hold = hold

    def submit(self, fn, binary, rows, left, count):
        self.intervals.append(([row[0] for row in rows], left, count))
        results = [(row[0], float(row[0])) for row in rows[left:left+count]]
        future = Future()
        if self.hold:
            self.waiting.append((future, results))
        else:
            future.set_result(results)
        return future


class MonitorTests(unittest.TestCase):
    def test_rate_uses_sensor_interval_and_excludes_anchor(self):
        rate = Rate()
        self.assertEqual(rate.observe(0, 90000), (None, None))
        for i in range(1, 32):
            fps, mbps = rate.observe(TICKS*i//30, 2000 if i == 1 else 1000)
            self.assertAlmostEqual(fps, 30)
            size = i*1000+1000 if i <= 30 else 30000
            self.assertAlmostEqual(mbps, size*8e-6*30/min(30, i))

    def test_batch_boundaries_and_final_tail(self):
        for frames in (1, 6, 7, 12, 13, 35):
            pool = BatchPool()
            scores = []
            quality = Quality(pool, None, 6, lambda i, v: scores.append(i))
            for i in range(frames):
                quality.observe(SimpleNamespace(sensor_id=i, raw=None), None)
            quality.finish()
            self.assertEqual(scores, list(range(frames)))
            for ids, left, count in pool.intervals:
                first = ids[left]
                self.assertEqual(ids, list(range(max(0, first-1), min(frames, first+count+1))))
            mean, lag = quality.current(frames-1)
            self.assertEqual(lag, 0)
            self.assertEqual(mean, (max(0, frames-30)+frames-1)/2)

    def test_slow_metric_drops_work_and_resets_average_at_gap(self):
        pool = BatchPool(hold=True)
        quality = Quality(pool, None, 2)
        for i in range(7):
            quality.observe(SimpleNamespace(sensor_id=i, raw=None), None)
        self.assertEqual(len(quality.pending), 2)
        self.assertEqual(quality.skipped, 2)
        self.assertEqual(quality.current(6), (None, None))
        for job, result in pool.waiting:
            job.set_result(result)
        pool.hold = False
        quality.finish()
        self.assertEqual(quality.current(6), (6., 0))
        self.assertEqual(quality.count, 5)


if __name__ == '__main__':
    unittest.main()
