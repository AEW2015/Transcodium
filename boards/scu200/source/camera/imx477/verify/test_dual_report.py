"""Exercise cam8 report and plot validation with tiny generated packet fixtures."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dual_capture as capture
import dual_plot
import dual_report
import av_bitrate
import cam8


def pictures(profile):
    for i in range(500):
        index = i % 120
        flags = dict(key=index == 0, first_cycles=10, last_cycles=100, tile_bytes=1)
        av1 = bytes.fromhex('12000a' if index == 0 else '120032') + b'x'
        av2 = cam8.packet_for_profile(b'x', index, profile)
        yield SimpleNamespace(profile=profile, raw=b'x', sensor_id=i, ticks=6250000*i,
                              completed_ns=0, packet_ns=10,
                              av1=SimpleNamespace(packet=av1, **flags),
                              av2=SimpleNamespace(packet=av2, **flags))


def fake_measure(folder, ref, ivf, codec, count, *, scene, source, keys, rows):
    # Only the encoder and quality measurement are synthetic. Write the same
    # score schema so the validators still check every size, hash and index.
    frames = [dict(frameNum=i, metrics=dict(vmaf=95)) for i in range(count)]
    (folder/'scores.json').write_text(json.dumps(dict(version='test', frames=frames)))
    lengths = [r['packet_bytes'] for r in rows]
    digest = capture.file_hash(ref)
    return dict(codec=codec, frames=count, scene=scene, source=source, color=capture.COLOR,
                model='test', vmaf_version='test', mean_vmaf=95, p05_vmaf=95, worst_index=0,
                visible_sha256=digest, reference_sha256=digest, ivf_sha256=capture.file_hash(ivf),
                decoder_sha256='test', decoded_visible_sha256=digest, key_indices=keys,
                native_bytes=sum(lengths), peak_bytes=max(lengths), mbps_at_30fps=sum(lengths)*240e-6/count)


class DualReportTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(capture, 'measure', fake_measure))
        # One byte per test picture instead of storing a full camera raster.
        stack.enter_context(patch.multiple(av_bitrate, RAW_BYTES=1, crop=lambda x: x))

    def fixture(self, profile):
        folder = self.root/str(profile)
        capture.save(folder, 'chart', 500, pictures(profile), 'J31 cam8 FPGA', image=Path(__file__))
        with patch('builtins.print'):
            result = capture.score(folder, (None, None))
        verified = dict(result['AV02'], supplied_image_sha256=result['supplied_image_sha256'],
                        model_matching_packets=500, stock_matching_frames=500)
        if profile in cam8.BURST_PROFILES:
            verified['profile'] = profile
        else:
            # Original Q80 and motion archives had no per-frame profile IDs.
            data = dual_report.load(folder/'capture.json')
            for row in data['rows']['AV02']:
                del row['profile']
            (folder/'capture.json').write_text(json.dumps(data))
        (folder/'verified.json').write_text(json.dumps(verified))
        return folder

    def test_supported_profiles(self):
        for profile in cam8.PROFILES:
            with self.subTest(profile=profile):
                folder = self.fixture(profile)
                result = dual_report.summarize(folder)
                self.assertEqual(result['AV02']['matched_model_packets'], 500)
                self.assertEqual(result['comparison']['windows'], 471)
                self.assertEqual(len(dual_plot.read(folder)[0][1]), 471)

    def test_relabelled_av2_rejected_even_if_all_profile_ids_match(self):
        for actual, label in ((cam8.PROFILE_DETAIL, cam8.PROFILE_ADAPTIVE),
                              (cam8.PROFILE_ADAPTIVE, cam8.PROFILE_DETAIL)):
            folder = self.fixture(actual)
            for name in ('capture', 'results', 'verified'):
                file = folder/f'{name}.json'
                run = dual_report.load(file)
                run['profile'] = label
                if name == 'capture':
                    for row in run['rows']['AV02']:
                        row['profile'] = label
                file.write_text(json.dumps(run))
            for check in (dual_report.summarize, dual_plot.read,
                          lambda path: capture.score(path, (None, None))):
                with self.subTest(label=label, check=check), self.assertRaisesRegex(
                        ValueError, 'profile disagree at frame 0'):
                    check(folder)

    def test_mixed_entropy_headers_rejected_at_inter(self):
        profile = cam8.PROFILE_ADAPTIVE
        frames = list(pictures(profile))
        frames[2].av2.packet = cam8.packet_for_profile(b'x', 2, cam8.PROFILE_DETAIL)
        folder = self.root/'mixed'
        capture.save(folder, 'chart', 500, frames, 'J31 cam8 FPGA', image=Path(__file__))
        with self.assertRaisesRegex(ValueError, 'profile disagree at frame 2'):
            capture.score(folder, (None, None))

    def test_stale_results(self):
        folder = self.fixture(cam8.PROFILE_ADAPTIVE)
        for file, path, bad in (
            ('results', ('AV02','peak_bytes'), 0),
            ('results', ('AV02','timing','sensor_fps'), 20),
            ('results', ('AV02','variation','rolling_mbps','max'), 0),
            ('results', ('comparison','rate_change_pct'), 999),
            ('results', ('AV01','min_vmaf'), 0),
            ('verified', ('decoder_sha256',), 'changed'),
            ('verified', ('supplied_image_sha256',), 'changed'),
            ('verified', ('profile',), cam8.PROFILE_DETAIL),
            ('capture', ('rows','AV02',1,'profile'), cam8.PROFILE_DETAIL),
            ('results', ('profile',), cam8.PROFILE_DETAIL),
        ):
            with self.subTest(file=file, path=path):
                target = folder/f'{file}.json'
                original = target.read_text()
                data = item = json.loads(original)
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = bad
                target.write_text(json.dumps(data))
                try:
                    with self.assertRaises(ValueError):
                        dual_report.summarize(folder)
                    if path[-1] == 'profile' and file != 'verified':
                        with self.assertRaises(ValueError):
                            dual_plot.read(folder)
                finally:
                    target.write_text(original)


if __name__ == '__main__':
    unittest.main()
