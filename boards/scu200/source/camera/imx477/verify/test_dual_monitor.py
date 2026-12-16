"""Deterministic dual monitor checks without a camera, decoder or CLI."""
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
import dual_monitor as monitor
import dual_monitor_view as view
from dual_movie import PairedMovie
from cam8 import PROFILE_ADAPTIVE, PROFILE_DETAIL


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
    def test_movie_preserves_pairs_and_existing_files(self):
        def export(folder, rows):
            self.assertEqual([r[:2] for r in rows], [(b'A', b'B'), (b'C', b'D')])
            self.assertEqual(rows[1][2]['keys'], ((False, True),))
            self.assertNotIn('history', rows[1][2])
            path = folder/'preview.mp4'
            path.write_bytes(b'complete')
            return path

        with TemporaryDirectory() as folder:
            target = Path(folder)/'take.mp4'
            with PairedMovie(target) as movie:
                p = fake(30)
                p.av1.packet, p.av2.packet = b'A', b'B'
                meta = dict(sensor_id=30, keys=((True, True),), history=[(1., 2.)])
                movie.add(p, meta)
                with self.assertRaises(ValueError):
                    movie.add(p, meta)
                with self.assertRaises(ValueError):
                    movie.finish(2)
                p = fake(31)
                p.av1.packet, p.av2.packet = b'C', b'D'
                meta.update(sensor_id=31, keys=((True, True), (False, True)))
                movie.add(p, meta)
                with patch('dual_movie._export', side_effect=export):
                    self.assertEqual(movie.finish(2), target)
            with self.assertRaises(FileExistsError), PairedMovie(target):
                self.fail('Replaced a previous recording')
            self.assertEqual(target.read_bytes(), b'complete')
            self.assertEqual(list(Path(folder).iterdir()), [target])

    def test_recording_keeps_all_packets_when_preview_skips_and_user_stops(self):
        decoded = bytes(monitor.VISIBLE_BYTES)
        seen, previews = [], []
        def interrupted():
            for i in range(5):
                p = fake(i)
                p.completed_ns = 0
                p.profile = PROFILE_DETAIL
                p.av1.packet, p.av2.packet = bytes(i+1), bytes(2*i+2)
                yield p
            raise KeyboardInterrupt

        def record(pair, values):
            seen.append((pair.sensor_id, values['sensor_id'], values['packet_bytes']))

        with (patch.object(monitor, 'decoder'), patch.object(monitor, 'ffmpeg'),
              patch.object(monitor, '_dav1d', return_value=nullcontext(lambda *_: decoded)),
              patch.object(monitor, 'decode', lambda stream, _: ((p, decoded) for p in stream.pictures())),
              patch.object(monitor, 'score_batch', return_value=[]),
              patch.object(monitor.Queue, 'qsize', return_value=3)):
            stats = monitor.run(interrupted(), lambda a,b,**v: previews.append(v['sensor_id']),
                                binary='unused', latest_only=True, on_pair=record)
        self.assertEqual(previews, [0, 4])
        self.assertEqual(seen, [(i, i, (i+1, 2*i+2)) for i in range(5)])
        self.assertEqual(stats['preview_skipped'], 4)
        self.assertEqual(stats['av1']['native_bytes'], 15)
        self.assertEqual(stats['av2']['native_bytes'], 30)

    def test_compact_recording_overlay(self):
        dark = bytes([16])*2073600 + bytes([128])*1036800
        light = bytes([235])*2073600 + bytes([128])*1036800
        with patch.object(view, '_text') as label:
            img = view.compact_panel(dark, light, profile=PROFILE_ADAPTIVE, status='REPLAY',
                                     sensor_id=42, fps=30, mbps=(4,2), vmaf=(90,95), lag=4,
                                     keys=[(False,True)], peak_30_mbps=(None, None), raw=True)
        self.assertEqual(img.shape, (478,1280,3))
        self.assertLess(img[38:398,:640].max(), 3)
        self.assertGreater(img[38:398,640:].min(), 251)
        words = [c.args[1] for c in label.call_args_list]
        for text in ('REPLAY', 'AV1', 'AV2', 'adaptive', '4.000', '2.000', '90.00', '95.00', 'KEY'):
            self.assertIn(text, words)
        self.assertTrue(any('lag 4 frames' in word for word in words))

    def test_max_packet_labels_and_summary(self):
        for profile, name in ((PROFILE_DETAIL, 'detail'), (PROFILE_ADAPTIVE, 'adaptive')):
            with self.subTest(profile=profile):
                self.check_panel(profile, name)

    def check_panel(self, profile, name):
        # The AV1 peak occurs on the first key and the AV2 peak on the next
        # inter. Neither is the final packet or a full 30-picture rate window.
        frames = []
        for i, sizes in enumerate(((37188, 5000), (100, 72832), (500, 145))):
            pair = fake(i)
            pair.profile, pair.completed_ns = profile, 0
            pair.ticks = pair.av1.ticks = pair.av2.ticks = i*6250000
            for item, size in zip((pair.av1, pair.av2), sizes):
                item.key, item.packet = i == 0, bytes(size)
            frames.append(pair)
        decoded = bytes(monitor.VISIBLE_BYTES)
        panels = []
        with (patch.object(monitor, 'decoder'), patch.object(monitor, 'ffmpeg'),
              patch.object(monitor, '_dav1d', return_value=nullcontext(lambda *_: decoded)),
              patch.object(monitor, 'decode', lambda stream, _: ((p, decoded) for p in stream.pictures())),
              patch.object(monitor, 'score_batch', return_value=[])):
            stats = monitor.run(frames, lambda a,b,**v: panels.append(v), binary='unused')
        final = panels[-1]
        self.assertEqual(stats['profile'], profile)
        self.assertTrue(all(v['profile'] == profile for v in panels))
        self.assertEqual(final['packet_bytes'], (500, 145))
        self.assertEqual(final['peak_packet_bytes'], (37188, 72832))
        self.assertEqual(final['peak_30_mbps'], (None, None))
        self.assertEqual(tuple(stats[k]['peak_packet_bytes'] for k in ('av1','av2')), (37188, 72832))
        with patch.object(view, '_text') as text:
            view.panel(decoded, decoded, **final)
        self.assertTrue(any(f'AV2 {name}' in call.args[1] for call in text.call_args_list))
        labels = [c.args[1] for c in text.call_args_list if c.args[1].startswith('MAX')]
        self.assertEqual(labels, ['MAX 37.2 kB', 'MAX 72.8 kB'])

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
            p.profile = 0x80380850
            with self.assertRaisesRegex(ValueError, 'Unknown cam8 profile'):
                monitor.run([p], None)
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
