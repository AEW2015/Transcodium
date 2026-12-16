"""Test report validation with synthetic score metadata and dummy AV2 tiles."""
import csv
import json
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory
import unittest

import compare_prototype as report
from av2_packet import packet
from cam7 import FRAME, ivf_header


class PrototypeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        clip = report.load(report.ARCHIVE/'replay.json')['clips']['cam3']
        n = clip['detail']['frames']
        sizes = []
        ivf = self.folder/'stream.ivf'
        with ivf.open('wb') as stream:
            stream.write(ivf_header(n))
            for i in range(n):
                unit = packet(b'x', i % 30, ac=True, motion=True)
                sizes.append(len(unit))
                stream.write(FRAME.pack(len(unit), i) + unit)
        values = [89, 90] + [95]*(n-2)
        frames = [dict(frameNum=i, metrics=dict(vmaf=v)) for i,v in enumerate(values)]
        (self.folder/'scores.json').write_text(json.dumps(dict(version=clip['libvmaf'], frames=frames)))
        self.info = dict(codec='AV02', color=report.COLOR, model=report.MODEL, vmaf_version=clip['libvmaf'],
                         frames=n, stock_matching_frames=n, key_indices=list(range(0,n,30)),
                         native_bytes=sum(sizes), peak_bytes=max(sizes), mbps_at_30fps=sum(sizes)*240e-6/n,
                         worst_index=0, mean_vmaf=fmean(values), p05_vmaf=95, extra_option=True,
                         ivf_sha256=report.file_hash(ivf), decoded_visible_sha256='1'*64,
                         reference_sha256=clip['reference_sha256'], visible_sha256=clip['visible_sha256'],
                         decoder_sha256=clip['decoder_sha256'])

    def compare(self, **changes):
        (self.folder/'quality.json').write_text(json.dumps({**self.info, **changes}))
        return report.compare('cam3', self.folder, self.folder/'out')

    def test_paired_windows(self):
        result = self.compare(frozen_tile_bytes=[1]*self.info['frames'])
        self.assertEqual(result['detail']['windows_above_5_5'], 1)
        self.assertEqual(result['prototype']['frames_below_90'], 1)
        self.assertTrue(result['prototype']['extra_option'])
        self.assertFalse(result['prototype_vs_detail']['frozen_matches_detail'])
        with (self.folder/'out/frames.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), self.info['frames'])
        for label in ('prototype', 'detail'):
            field = label+'_mbps_30'
            self.assertEqual(rows[28][field], '')
            first = sum(int(row[label+'_bytes']) for row in rows[:30])
            self.assertEqual(float(rows[29][field]), first*8/1e6)

    def test_frozen_lengths_include_obu_size(self):
        lengths = [12, 127, 16384]
        sizes = [len(packet(bytes(n), i, ac=True, motion=True)) for i,n in enumerate(lengths)]
        self.assertTrue(report.frozen_matches((sizes, {0}, [], []), lengths))

    def test_reject_unpaired_or_stale(self):
        for field in ('reference_sha256', 'visible_sha256', 'decoder_sha256', 'ivf_sha256',
                      'codec', 'vmaf_version', 'stock_matching_frames', 'native_bytes', 'key_indices'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.compare(**{field: 'changed'})


if __name__ == '__main__':
    unittest.main()
