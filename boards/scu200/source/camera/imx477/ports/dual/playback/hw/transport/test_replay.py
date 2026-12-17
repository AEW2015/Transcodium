"""Queue/driver tests. No PCIe endpoint, encoder or video source is required."""
from collections import deque
import ctypes as ct
from pathlib import Path
import sys
from tempfile import TemporaryFile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from replay import INPUT_BYTES, INPUT_FORMAT, MAX_RESULT_BYTES, MIN_RESULT_BYTES, RAW_BYTES, replay
from capture import Info, Job, Limits, ioctl_number


class Driver:
    """Exercise the existing host/capture.py ioctl and byte-copy implementation."""
    def __init__(self):
        self.input_format = INPUT_FORMAT
        self.queue = deque()
        self.enqueued = self.reaped = self.high_water = self.resets = 0
        self.reorder = self.fail = self.stall = False
        self.busy = True
        self.initial_fill = 2

    def ioctl(self, fd, request, buf=None, mutate=None):
        if request == ioctl_number(2, 0x50, Info):
            buf[:] = bytes(Info(signature=0x53435003, capacity=MAX_RESULT_BYTES, queue_depth=2))
        elif request == ioctl_number(2, 0x55, Limits):
            buf[:] = bytes(Limits(INPUT_BYTES, MAX_RESULT_BYTES))
        elif request == ioctl_number(2, 0x56, ct.c_uint32):
            buf[:] = bytes(ct.c_uint32(self.input_format))
        elif request == ioctl_number(0, 0x51):
            self.resets += 1
        elif request == ioctl_number(1, 0x53, Job):
            job = Job.from_buffer_copy(buf)
            assert job.tag == job.pts == self.enqueued
            assert job.input_bytes == INPUT_BYTES and job.output_capacity == MAX_RESULT_BYTES
            assert ct.string_at(job.input, 1) == ct.string_at(job.input + INPUT_BYTES - 1, 1) == bytes([job.tag & 1])
            if self.busy or self.stall:
                self.busy = False
                raise BlockingIOError
            self.enqueued += 1
            self.queue.append(job.tag)
            self.high_water = max(self.high_water, len(self.queue))
            assert self.high_water <= 2
        elif request == ioctl_number(3, 0x54, Job):
            # Hold the first completion until the prefetch reached the second slot.
            if self.enqueued < self.initial_fill:
                raise BlockingIOError
            job = Job.from_buffer(buf)
            index = self.queue.popleft()
            job.result_tag = index + int(self.reorder)
            job.result_pts = index
            job.status = 6 if self.fail else 2
            job.error_code = 4 if self.fail else 0
            job.output_bytes = MIN_RESULT_BYTES
            ct.memset(job.output, index, job.output_bytes)
            self.reaped += 1
        else:
            raise AssertionError(f'Unknown ioctl {request:#x}')
        return 0


def pairs(n):
    for i in range(n):
        yield bytes([i]) * RAW_BYTES, bytes([i & 1]) * INPUT_BYTES


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.driver = Driver()
        fake = patch('capture.fcntl.ioctl', self.driver.ioctl)
        fake.start()
        self.addCleanup(fake.stop)

    def play(self, source, callback=lambda *_: None, timeout=1):
        with TemporaryFile() as handle:
            return replay(source, callback, device=f'/proc/self/fd/{handle.fileno()}', timeout=timeout)

    def test_queue(self):
        seen = []
        def capture(i, raw, result, latency):
            self.assertGreaterEqual(latency, 0)
            self.assertEqual((raw[0], raw[-1], len(raw)), (i, i, RAW_BYTES))
            self.assertEqual((result[0], result[-1], len(result)), (i, i, MIN_RESULT_BYTES))
            seen.append(i)

        stats = self.play(pairs(5), capture)
        self.assertEqual(seen, list(range(5)))
        self.assertEqual(self.driver.high_water, 2)
        self.assertEqual(self.driver.resets, 1)
        self.assertEqual(stats['frames'], 5)
        self.assertEqual(stats['input_bytes'], 5 * INPUT_BYTES)
        self.assertEqual(stats['output_bytes'], 5 * MIN_RESULT_BYTES)
        self.assertGreater(stats['fps'], 0)

    def test_rolling_slots(self):
        # Reuse immutable source bytes and verify the full 32-bit descriptor
        # sequence beyond both slot wrap and the simulator's 8-bit index.
        buffers = list(pairs(2))
        def capture(i, raw, result, latency):
            self.assertEqual(raw[0], i & 1)
            self.assertEqual(result[0], i & 255)
        stats = self.play((buffers[i & 1] for i in range(259)), capture)
        self.assertEqual(stats['frames'], 259)
        self.assertEqual(self.driver.resets, 1)

    def test_single_frame(self):
        self.driver.initial_fill = 1
        self.assertEqual(self.play(pairs(1))['frames'], 1)

    def test_camera_refused_before_reset(self):
        self.driver.input_format = int.from_bytes(b'cam8', 'little')
        with self.assertRaisesRegex(RuntimeError, 'yuy8'):
            self.play(pairs(2))
        self.assertEqual(self.driver.resets, 0)

    def test_empty_or_invalid_pair(self):
        for source in ([], [(b'', b'')]):
            with self.assertRaises(ValueError):
                self.play(source)
        self.assertEqual(self.driver.enqueued, 0)

    def test_unverified_eof(self):
        def source():
            yield from pairs(3)
            raise ValueError('hash failure')
        with self.assertRaisesRegex(ValueError, 'hash failure'):
            self.play(source())

    def test_out_of_order(self):
        self.driver.reorder = True
        with self.assertRaisesRegex(RuntimeError, 'Out-of-order'):
            self.play(pairs(2))

    def test_bad_completion(self):
        self.driver.fail = True
        with self.assertRaisesRegex(RuntimeError, 'Invalid CPR8'):
            self.play(pairs(2))

    def test_stall(self):
        self.driver.stall = True
        with self.assertRaises(TimeoutError):
            self.play(pairs(2), timeout=0.01)


if __name__ == '__main__':
    unittest.main()
