"""Offline CPR7 transport, negative controls and stock-decoder end-to-end checks."""
import json
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import urlopen

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
sys.path.insert(0, str(CAMERA.parents[4]/'codecs/av2/verify'))
import av2_benchmark as bench
import av2_live as live
import cam7
from av2_packet import packet

RAW = struct.pack('<Q128s', 0, b'\x80'*128)*24480


def wire(tile=b'x'*129, number=0, flags=1, quant=80, layout=2, magic=b'CPR7'):
    records = b''.join(struct.pack('<Q128s', 1, tile[i:i+128]) for i in range(0,len(tile),128))
    trailer = struct.pack('<QQIIII4sHHIIHHHHII', 2**34+number, 2**42+number*6250000,
                          187500000, flags, 2500, 5500000, magic, 7, 64,
                          len(tile), 3133440, 1920, 1080, 1088, layout, quant, 0)
    return RAW[:136] + records + RAW[136:] + trailer


class HostTest(unittest.TestCase):
    def test_driver_rejects_cam6_before_queue_reset(self):
        with TemporaryDirectory() as directory, patch.object(cam7, 'Camera') as driver:
            device = Path(directory)/'device'
            device.touch()
            codec = driver.return_value
            codec.input_format = int.from_bytes(b'cam6', 'little')
            with self.assertRaisesRegex(cam7.PairingError, 'cam7'):
                list(cam7.camera(1, paired=False, device=device))
            codec.reset.assert_not_called()

    def test_queued_completions(self):
        with TemporaryDirectory() as directory, patch.object(cam7, 'Camera') as driver:
            device = Path(directory)/'device'
            device.touch()
            codec = driver.return_value
            codec.input_format = int.from_bytes(b'cam7', 'little')
            codec.capacity = 4*1024*1024
            codec.queue_depth = 2
            codec.pair_packer = None
            codec.enqueue.return_value = (0,0)
            codec.reap.side_effect = [
                (0, 100+i, SimpleNamespace(result_tag=i, result_pts=i), wire(number=i, flags=int(i == 0)))
                for i in range(3)]
            frames = list(cam7.camera(3, paired=False, device=device))
            self.assertEqual([f.completed_ns for f in frames], [100,101,102])
            self.assertEqual([call.args for call in codec.enqueue.call_args_list],
                             [(b'cam7', n, n, None) for n in range(3)])
            codec.reap.side_effect = [(0,0,SimpleNamespace(result_tag=0, result_pts=1),wire())]
            with self.assertRaisesRegex(cam7.PairingError, 'Out-of-order'):
                list(cam7.camera(1, paired=False, device=device))

    def test_record_interleave_and_key_recovery(self):
        parser = cam7.Parser(paired=True)
        for i, pos in enumerate((0,1,2,0)):
            tile = bytes(range(129))
            f = parser.parse(wire(tile, i, int(pos == 0)), 0)
            self.assertEqual(f.packet, packet(tile, pos))
            self.assertEqual(cam7.crop(f.raw), b'\x80'*3110400)
            self.assertEqual(f.sensor_id, 2**34+i)
            self.assertEqual(f.ticks, 2**42+i*6250000)

    def test_layout_packetizer_and_recovery(self):
        tile = b'abc'
        self.assertNotEqual(packet(tile, 0), packet(tile, 0, ac=True))
        for paired in (True, False):
            parser = cam7.Parser(paired=paired)
            for i in range(2):
                frame = parser.parse(wire(tile,i,int(i == 0),layout=3),0)
                self.assertEqual(frame.layout,3)
                self.assertEqual(frame.packet,packet(tile,i,ac=True))
            with self.assertRaisesRegex(cam7.PairingError, 'layout'):
                parser.parse(wire(tile,2,1,layout=2),0)
            with self.assertRaisesRegex(cam7.PairingError, 'keyframe'):
                parser.parse(wire(tile,3,0,layout=2),0)
            self.assertEqual(parser.parse(wire(tile,4,1,layout=2),0).layout,2)

    def test_capture_layout(self):
        self.assertEqual(bench.capture_layout(dict(frames=[{}, {}])),2)
        for layout in (2,3):
            rows = [dict(layout=layout) for _ in range(2)]
            self.assertEqual(bench.capture_layout(dict(layout=layout,frames=rows)), layout)
            rows[1]['layout'] = 5-layout
            with self.assertRaisesRegex(ValueError,'layout'):
                bench.capture_layout(dict(layout=layout,frames=rows))
        with self.assertRaisesRegex(ValueError,'layout'):
            bench.capture_layout(dict(layout=4,frames=[dict(layout=4)]))

    def test_bad_status_geometry_tags_and_padding(self):
        for item in [wire(flags=i) for i in (2,3,4,8,16)] + [
                wire(magic=b'CPR6'), wire(layout=1), wire(layout=4), wire(quant=79), wire(b''), wire()[:-1],
                wire(bytes(6360*128+1))]:
            with self.assertRaises(cam7.PairingError):
                cam7.Parser(paired=False).parse(item, 0)
        for offset in (0,7,136,407,-65,-64+16,-64+36,-64+44,-64+48,-64+60):
            item = bytearray(wire())
            item[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(cam7.PairingError):
                cam7.Parser(paired=True).parse(item, 0)

    def test_reject_inter_after_loss(self):
        for gap in (0,2):
            parser = cam7.Parser(paired=False)
            parser.parse(wire(), 0)
            with self.assertRaises(cam7.PairingError):
                parser.parse(wire(number=gap,flags=0), 0)
            with self.assertRaisesRegex(cam7.PairingError, 'keyframe'):
                parser.parse(wire(number=gap+1,flags=0), 0)
            self.assertTrue(parser.parse(wire(number=gap+2), 0).key)

    def test_late_reader_must_wait_for_key(self):
        stream = live.Stream(depth=2)
        parser = cam7.Parser(paired=False)
        reader = stream.pictures()
        stream.publish(parser.parse(wire(), 0))
        self.assertTrue(next(reader).key)
        for i in range(1,6):
            stream.publish(parser.parse(wire(number=i, flags=int(i == 4)), 0))
        stream.finish()
        self.assertEqual([f.sensor_id for f in reader], [2**34+4, 2**34+5])

    def test_reject_mismatched_inputs(self):
        x = dict(codec='AV01', source='test', scene='scene', color=bench.COLOR, frames=12,
                 model=bench.MODEL, vmaf_version='test', visible_sha256='x',
                 reference_sha256='y', native_bytes=100, mean_vmaf=80)
        y = dict(x, codec='AV02', native_bytes=75, mean_vmaf=81)
        self.assertEqual(bench.compare(x, y)['rate_change_pct'], -25)
        self.assertIsNone(bench.estimate_at_rate(x, [y]))
        z = dict(y, native_bytes=125, mean_vmaf=85)
        self.assertEqual(bench.estimate_at_rate(x, [z, y]), 83)
        for field in ('color','model','frames','vmaf_version','visible_sha256','reference_sha256'):
            with self.assertRaises(ValueError):
                bench.compare(x, dict(y, **{field:'invalid'}))

    def test_ivf_and_obu_loopback(self):
        stream = live.Stream()
        parser = cam7.Parser(paired=False)
        frames = [parser.parse(wire(number=i, flags=int(i == 0)), 0) for i in range(3)]
        for f in frames:
            self.assertIsNone(f.raw)
            stream.publish(f)
        stream.finish()
        with live.serve(stream, 0) as url:
            with urlopen(url+'/live.ivf', timeout=2) as response:
                self.assertEqual(response.read(), cam7.ivf_header() +
                                 b''.join(live.ivf_frame(f,i) for i,f in enumerate(frames)))
            with urlopen(url+'/live.obu', timeout=2) as response:
                self.assertEqual(response.read(), b''.join(f.packet for f in frames))

    def test_notebook_cells(self):
        for path in (CAMERA/'camera-av2-low-latency.ipynb', CAMERA/'camera-paired-su45-av2.ipynb'):
            for cell in json.loads(path.read_text())['cells']:
                if cell['cell_type'] == 'code':
                    self.assertFalse(cell['outputs'])
                    compile(''.join(cell['source']), str(path), 'exec')

    @unittest.skipUnless((bench.AVM/'avmdec').is_file() and shutil.which('vmaf'),
                         'Need pinned avmdec and vmaf on PATH')
    def test_stock_decoder_and_vmaf(self):
        from sequence import Encoder
        from ac_encoder import ACEncoder
        for layout, model in ((2, Encoder), (3, ACEncoder)):
            with self.subTest(layout=layout):
                self.check_capture(layout, model())

    def check_capture(self, layout, encoder):
        from sequence import vectors
        from av2_check_capture import verify
        paired = cam7.Parser(paired=True)
        stream = live.Stream()
        frames, expected = [], []
        for i, raw in enumerate(vectors(False)):
            # A step inside one 16x16 block has zero DC residual. Its
            # disappearance exercises nonzero AC again on the first inter.
            if i == 0:
                raw = bytearray(raw)
                for y in range(96,112):
                    raw[y*1920+64:y*1920+80] = bytes([96])*8 + bytes([160])*8
            index, tile, native, recon = encoder.encode(raw)
            completion = bytearray(wire(tile,i,int(index == 0),layout=layout))
            # Translate changed regions into the camera's interleaved word order.
            if i != 2:
                x0,y0,side = (832,416,256) if i else (64,96,16)
                for y in range(y0,y0+side):
                    for x in range(x0,x0+side,4):
                        off = (y//2)*5760 + (1920 + (x//8)*16 + x%8 if y%2 else x)
                        pos = (off//128)*136 + 8 + off%128 + (136*((len(tile)+127)//128))
                        completion[pos:pos+4] = raw[1920*y+x:1920*y+x+4]
            f = paired.parse(completion, 0)
            self.assertEqual(f.raw, raw)
            self.assertEqual(f.packet, native)
            frames.append(f)
            expected.append(recon)
            stream.publish(f)
        stream.finish()
        actual = [p for _, p in live.decode(stream, bench.decoder())]
        self.assertEqual(actual, expected)
        with TemporaryDirectory() as tmp, patch.object(bench, 'camera', return_value=iter(frames)):
            folder = Path(tmp)/'test'
            self.assertEqual(bench.record(folder, 'synthetic', frames=3)['sensor_fps'], 30)
            manifest = json.loads((folder/'capture.json').read_text())
            self.assertEqual(manifest['layout'], layout)
            self.assertTrue(all(row['layout'] == layout for row in manifest['frames']))
            if layout == 2:
                # Existing captures have no layout fields.
                del manifest['layout']
                for row in manifest['frames']:
                    del row['layout']
                (folder/'capture.json').write_text(json.dumps(manifest))
            result = bench.score(folder)
            self.assertEqual(result['layout'], layout)
            self.assertEqual(result['key_indices'], [0])
            checked = verify(folder)
            self.assertEqual(checked['model_matching_packets'], 3)
            self.assertEqual(checked['layout'], layout)
            self.assertEqual(result['native_bytes'], sum(len(f.packet) for f in frames))
            self.assertEqual((folder/'decoded.i420').read_bytes(), b''.join(expected))
            with (folder/'av2.ivf').open('r+b') as out:
                out.seek(-1, 2)
                out.write(bytes([frames[-1].packet[-1]^1]))
            with self.assertRaisesRegex(ValueError, 'Packet mismatch'):
                bench.score(folder)


if __name__ == '__main__':
    unittest.main()
