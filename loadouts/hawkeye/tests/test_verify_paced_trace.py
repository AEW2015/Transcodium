#!/usr/bin/env python3
"""Deterministic acceptance and geometry checks for the public paced scorer."""

import hashlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_paced_trace import NS_PER_SECOND, REPLAY_SIZES, score


def fixture(fps, seconds, latency, transport='pcie-dma', timing=True):
    group = []
    for index in range(6):
        group.append({'input_sha256': hashlib.sha256(bytes([index])).hexdigest(),
                      'output_sha256': hashlib.sha256(bytes([index + 6])).hexdigest(),
                      'input_bytes': 37 + index, 'output_bytes': 21 + index,
                      'random_access': index == 0, 'keyframe': index == 0})
    persona = 10 if fps == 24 else 11 if fps == 15 else 1
    output_size = REPLAY_SIZES[fps]
    start = 927_000_000_000
    frames = []
    for index in range(fps * seconds):
        release = start + index * NS_PER_SECOND // fps
        done = release + latency(index)
        frames.append(group[index % 6] | {'sequence': index, 'fixture_index': index % 6, 'pts': index, 'dts': index,
                                         'scheduled_release_ns': release, 'uploaded_ns': release + 1,
                                         'submitted_ns': release + 2, 'fenced_ns': done - 1, 'host_complete_ns': done})
    header = {'scheduled_fps': fps, 'output_size': output_size, 'persona_id': persona,
              'release_clock': 'CLOCK_MONOTONIC', 'start_ns': start, 'drained_ns': frames[-1]['host_complete_ns'],
              'outstanding_at_drain': 0, 'transport': transport, 'routed_timing_pass': timing}
    return [header, *frames], {'frames': group, 'output_size': output_size, 'persona_id': persona}


class Pacing(unittest.TestCase):
    def evaluate(self, fps, seconds, latency, *, transport='pcie-dma', timing=True, playout=70_000_000):
        trace, manifest = fixture(fps, seconds, latency, transport, timing)
        return score(trace, manifest, fps, seconds, playout, 4)

    def test_40hz_qualified_and_25ms_counts(self):
        report = self.evaluate(40, 600, lambda index: 30_000_000 + index % 2)
        self.assertTrue(report['qualified'])
        self.assertEqual(report['completed_pictures'], 24000)
        self.assertEqual(report['latency_exceeds_release_period'], 24000)
        self.assertEqual(report['deadline_misses'], 0)
        self.assertEqual(report['backlog_at_minute_end'], [1] * 10)
        self.assertTrue(report['no_backlog_growth'])

    def test_40hz_cannot_qualify_using_30fps_threshold(self):
        report = self.evaluate(40, 600, lambda index: 55_300_000 if index == 23999 else 30_100_000)
        self.assertFalse(report['qualified'])
        self.assertFalse(report['cadence_pass'])
        self.assertGreater(report['measured_first_to_last_fps'], 30)
        self.assertTrue(report['no_backlog_growth'])
        self.assertEqual(report['deadline_misses'], 0)

    def test_32hz_rejects_backlog_growth_before_final_drain(self):
        report = self.evaluate(32, 600, lambda index: 20_000_000 if index < 9600 else 40_000_000)
        self.assertFalse(report['qualified'])
        self.assertTrue(report['cadence_pass'])
        self.assertFalse(report['no_backlog_growth'])
        self.assertEqual(report['baseline_scheduled_backlog'], 0)
        self.assertEqual(report['scheduled_backlog_at_end'], 1)
        self.assertEqual(report['peak_scheduled_backlog'], 2)
        self.assertEqual(report['deadline_misses'], 0)

    def test_32hz_legacy_manifest_and_qualification(self):
        trace, manifest = fixture(32, 600, lambda _: 20_000_000)
        del manifest['output_size']
        self.assertTrue(score(trace, manifest, 32, 600, 50_000_000, 1)['qualified'])

    def test_larger_rasters_use_their_own_cadences_and_geometry(self):
        for fps, seconds in ((24, 1), (15, 2)):
            with self.subTest(fps=fps):
                trace, manifest = fixture(fps, seconds, lambda _: 4_000_000)
                report = score(trace, manifest, fps, seconds, 50_000_000, 1)
                self.assertEqual(report['output_size'], REPLAY_SIZES[fps])
                self.assertTrue(report['qualified'])
                trace[0]['output_size'] = [1920, 1080]
                with self.assertRaisesRegex(ValueError, 'trace profile'):
                    score(trace, manifest, fps, seconds, 50_000_000, 1)
                manifest['output_size'] = [1920, 1080]
                with self.assertRaisesRegex(ValueError, 'invalid HawkEye schedule'):
                    score(trace, manifest, fps, seconds, 50_000_000, 1)

    def test_short_or_non_dma_traces_remain_diagnostic(self):
        self.assertFalse(self.evaluate(40, 3, lambda _: 10_000_000)['qualified'])
        self.assertFalse(self.evaluate(24, 1, lambda _: 10_000_000, transport='pcie-pio')['qualified'])
        self.assertFalse(self.evaluate(15, 2, lambda _: 10_000_000, timing=False)['qualified'])


if __name__ == '__main__':
    unittest.main()
