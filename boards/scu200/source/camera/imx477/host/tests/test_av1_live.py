"""Regression tests for the fixed-key live channel, independent of a camera."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from time import monotonic_ns
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from av1_live import Channel, FILE_HEADER, IVF, TICKS, watch


class LatestTest(unittest.TestCase):
    def setUp(self):
        self.channel = Channel()

    def put(self, i, key=False, adaptive=True):
        self.channel.publish(i+100, (i+1)*TICKS//30, key, adaptive,
                             bytes([i])*1000, monotonic_ns())

    def test_late_join_and_stalled_reader(self):
        for i in range(155):
            self.put(i, i in (0, 37, 39, 135))
        for cursor in (-1, 0, 37, 45, 134):
            key = self.channel.next(cursor)
            self.assertEqual(key.index, 135)
            self.assertTrue(key.key)
            last = self.channel.next(key.index)
            self.assertEqual(last.index, 154)
            self.assertEqual(last.packet, bytes([154])*1000)
        self.assertEqual(self.channel.next(145).index, 154)

    def test_skip_inter_and_exact_sensor_rate(self):
        self.put(0, True, False)
        self.put(1, False, False)
        self.put(2, False, False)
        self.assertEqual(self.channel.next(0).index, 2)
        self.assertAlmostEqual(self.channel.latest.fps, 30)
        self.assertAlmostEqual(self.channel.latest.mbps, .24)
        self.put(6, False, False)
        self.assertEqual(self.channel.gaps, 3)
        self.assertEqual(self.channel.next(2).sensor, 106)

    def test_invalid_start_sequence_and_profile_switch(self):
        with self.assertRaises(ValueError):
            self.put(0)
        self.put(0, True)
        with self.assertRaises(ValueError):
            self.put(0, True)
        with self.assertRaises(ValueError):
            self.put(1, adaptive=False)
        with self.assertRaises(ValueError):
            self.channel.publish(102, TICKS//30-1, False, True, b'data', monotonic_ns())

    def test_stop_and_errors_wake_readers(self):
        with ThreadPoolExecutor(2) as pool:
            normal = pool.submit(self.channel.next, -1)
            self.channel.finish()
            self.assertIsNone(normal.result(1))
            other = Channel()
            failed = pool.submit(other.next, -1)
            other.finish(TimeoutError('sensor'))
            with self.assertRaises(TimeoutError):
                failed.result(1)

    def test_invalid_settings_before_device_open(self):
        self.assertEqual((len(FILE_HEADER), FILE_HEADER[:4], FILE_HEADER[8:12], IVF.size),
                         (32,b'DKIF',b'AV01',12))
        for settings in [dict(width=1),dict(seconds=-1),dict(quality=500),dict(port=None,show=False)]:
            with self.assertRaises(ValueError):
                watch(**settings)


if __name__ == '__main__':
    unittest.main()
