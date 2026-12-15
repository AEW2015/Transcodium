"""Offline checks for the measured window and context at VMAF batch edges."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import paired_monitor as monitor
from paired_timeline import timeline


def sample(index, size, score, gap=0):
    return monitor.Sample(index, 12+index+gap, 1000+50*index, 1500, 3133440, size, score)


class MonitorTest(unittest.TestCase):
    def test_stream_notebook_requires_cam6_before_starting_monitor(self):
        import live_cam3
        import watch_paired
        with patch.object(watch_paired, 'reload'), patch.object(watch_paired, 'Path') as path, \
                patch.object(live_cam3, 'camera_format', return_value='cam5') as probe, \
                patch.object(monitor, 'capture_live') as capture:
            path.return_value.glob.return_value = ['mock-device']
            with self.assertRaisesRegex(RuntimeError, 'Required cam6.*cam5'):
                watch_paired.watch(frames=2, required_format='cam6')
            probe.assert_called_once_with('mock-device')
            capture.assert_not_called()

    def test_timeline_uses_ticks_and_excludes_first_packet(self):
        rows = [sample(i, 500000 if not i else 20000, 90 if not i else 96)
                for i in range(32)]
        with TemporaryDirectory() as directory:
            plot = timeline(rows, monitor.metrics, save_to=directory)
            ElementTree.fromstring(plot)
            self.assertEqual(plot, (Path(directory)/'timeline.svg').read_text())
            self.assertIn('4.80 Mb/s overall', plot)
            self.assertIn('31/32 above 90', plot)
            self.assertIn('90.00 minimum', plot)
            page = (Path(directory)/'timeline.html').read_text()
            self.assertIn('max="32"', page)
            self.assertIn('aria-label="Pair number"', page)

    def test_short_timeline_and_invalid_clock(self):
        first, second = sample(0, 20000, 93), sample(1, 15000, 94)
        self.assertIn('3.60 Mb/s overall', timeline([first,second],monitor.metrics))
        for rows in ([first], [second,first], [first,first]):
            with self.assertRaises(ValueError):
                timeline(rows, monitor.metrics)

    def test_all_pairs_paced_by_ticks_despite_variable_render_time(self):
        count = 16
        shown = []
        clock = [0.0]
        def advance(seconds):
            clock[0] += seconds
        def render(*args, **kwargs):
            advance(0.008 if len(shown) % 2 else 0.014)
        def show(jpg, stats):
            shown.append(stats['frame_id'])

        with TemporaryDirectory() as directory, \
                patch.object(monitor, 'score_batch', return_value=[93.5]*8), \
                patch.object(monitor, 'panel', side_effect=render) as draw, \
                patch.object(monitor, 'jpeg', return_value=b'test'), \
                patch.object(monitor, 'time') as timer:
            timer.monotonic.side_effect = lambda: clock[0]
            timer.sleep.side_effect = advance
            m = monitor.Monitor(Path(directory), None, show, count)
            m.started = 0
            # Use 25 Hz to detect a hard-coded 30 Hz interval.
            for start in (0, 8):
                batch = [((i,i+10,i*40,1000,3133440,17000),b'',b'')
                         for i in range(start,start+8)]
                m.score(batch,0,8)
            m.screen.put(None)
            m.present()
            report = m.display_report()
            self.assertEqual(shown,list(range(10,26)))
            self.assertEqual([len(c.kwargs['history']) for c in draw.call_args_list],
                             list(range(1,17)))
            self.assertEqual(report['skipped_updates'],0)
            self.assertAlmostEqual(report['sent_fps'],25)
            self.assertAlmostEqual(report['max_update_gap_ms'],40)

    def test_interval_rates(self):
        rows = [sample(0, 50000, 94), sample(1, 15000, 91), sample(2, 25000, 93)]
        self.assertIsNone(monitor.metrics(rows[:1])['av1_mbps'])
        values = monitor.metrics(rows)
        self.assertAlmostEqual(values['raw_mbps'], 752.0256)
        self.assertAlmostEqual(values['av1_mbps'], 4.8)
        self.assertEqual(values['fps'], 30)
        self.assertEqual(values['gaps'], 0)
        self.assertEqual(values['frame_vmaf'], 93)
        self.assertAlmostEqual(monitor.metrics(rows,window=1)['av1_mbps'], 6)
        self.assertEqual(monitor.metrics(rows,window=2)['mean_vmaf'], 92)
        self.assertEqual(monitor.metrics(rows+[sample(3, 15000, 91, gap=1)])['gaps'],1)

    def test_temporal_neighbors_are_context_only(self):
        def fake_report(binary, pairs, **unused):
            return {'frames':[{'metrics':{'vmaf': raw}} for raw, _ in pairs]}
        with patch.object(monitor, 'window_report', fake_report):
            for left,n,right in [(0,8,1),(1,8,1),(1,1,0),(0,2,0)]:
                items = [(None, i, None) for i in range(left+n+right)]
                self.assertEqual(monitor.score_batch(None,items,left,n),list(range(left,left+n)))

    def test_reject_incomplete_scores(self):
        with patch.object(monitor,'window_report',return_value={'frames':[]}):
            with self.assertRaises(RuntimeError):
                monitor.score_batch(None,[(None,1,1)],0,1)


if __name__ == "__main__":
    unittest.main()
