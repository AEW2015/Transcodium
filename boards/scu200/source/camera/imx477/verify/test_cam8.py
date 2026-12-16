"""Offline CPR8 grammar, common input, independent references and driver checks."""
from itertools import permutations, product
from pathlib import Path
from random import Random
from runpy import run_path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

CAMERA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAMERA/'host'))
import cam6
import cam8
from av2_packet import _frame, packet

av1_header = run_path(str(CAMERA/'ports/su45/host/pack.py'))['frame_header']
WORD = struct.Struct('<Q128s')
END = struct.Struct('<QQIIII4sHHIIIIII')
ID, TICK = 2**36+31, 2**46+100


def records(kind, data):
    return b''.join(WORD.pack(kind,data[i:i+128]) for i in range(0,len(data),128))


WORDS = Random(477).randbytes(3110400) + b'\x80'*23040
RAW = records(0, WORDS)
TILE1 = Random(1).randbytes(129)
TILE2 = Random(2).randbytes(257)


def wire(i=0, flags=5, *, one=TILE1, two=TILE2, raw=RAW):
    # Split a raw row pair. The AV2 tail finishes before the AV1 tail.
    a,b = records(1,one),records(2,two)
    body = (a[:136] + raw[:15*136] + b[:136] + raw[15*136:-136]
            + b[136:] + a[136:] + raw[-136:])
    return bytearray(body + END.pack(ID+i,TICK+i*6249107,187500000,flags,42010,3290000,
                                     b'CPR8',8,64,len(one),len(two),42480,3000000,
                                     3133440,0x80380350))


def change(original, offset, fmt, value):
    out = original.copy()
    struct.pack_into('<'+fmt,out,len(out)-64+offset,value)
    return out


class Cam8Test(unittest.TestCase):
    def test_independent_keys_and_shared_source(self):
        expected = cam6._planar(WORDS)
        for module in (cam8.np, None):
            with patch.object(cam8,'np',module):
                parser = cam8.Parser()
                for i, (a,b) in enumerate(((0,0),(1,1),(0,2),(1,0),(2,1),(0,0))):
                    payload = wire(i, int(a==0) | (int(b==0)<<2))
                    pic = parser.parse(memoryview(payload).toreadonly(), 100+i)
                    payload[:] = bytes(len(payload))  # Driver can reuse the entire slot.
                    self.assertIsInstance(pic.raw, bytes)
                    self.assertEqual(pic.raw,expected)
                    for item in (pic, pic.av1, pic.av2):
                        self.assertEqual((item.sensor_id,item.ticks), (ID+i,TICK+i*6249107))
                        self.assertEqual(item.completed_ns,100+i)
                        self.assertEqual(item.packet_ns,pic.packet_ns)
                    self.assertEqual((pic.av1.index,pic.av2.index),(a,b))
                    self.assertEqual((pic.av1.key,pic.av2.key),(a==0,b==0))
                    self.assertEqual((pic.av1.first_cycles,pic.av1.last_cycles),(42010,3290000))
                    self.assertEqual((pic.av2.first_cycles,pic.av2.last_cycles),(42480,3000000))
                    self.assertEqual((pic.av1.tile_bytes,pic.av2.tile_bytes),(129,257))
                    self.assertEqual(pic.av1.packet,av1_header(i,129,key=a==0)[12:]+TILE1)
                    self.assertEqual(pic.av2.packet,packet(TILE2,b,ac=True))

    def test_motion_profile_qindex(self):
        self.assertEqual(cam8.PROFILE, 0x80380350)
        self.assertEqual(cam8.PROFILE_MOTION, 0x80380450)
        self.assertEqual(cam8.PROFILE_BURST, 0x80380550)
        self.assertEqual(cam8.PROFILE_DETAIL, 0x80380650)
        self.assertEqual(cam8.PROFILE_ADAPTIVE, 0x80380750)
        self.assertEqual(cam8.PROFILES_BY_NAME['detail'], cam8.PROFILE_DETAIL)
        self.assertEqual(cam8.PROFILES_BY_NAME['adaptive'], cam8.PROFILE_ADAPTIVE)
        self.assertEqual(cam8.DETAIL_PROFILES, (cam8.PROFILE_DETAIL, cam8.PROFILE_ADAPTIVE))
        self.assertEqual(cam8.BURST_PROFILES, (cam8.PROFILE_BURST, *cam8.DETAIL_PROFILES))
        for motion in (True, False):
            for i in range(120):
                header = _frame(i, motion=motion)
                bits = ''.join(f'{v:08b}' for v in header)
                start = 27 if i else 15
                self.assertEqual(int(bits[start:start+8], 2), 128 if motion and i else 80)
                self.assertEqual(bits[start-1], '1')
                if motion:
                    adaptive = _frame(i, motion=True, adaptive=True)
                    self.assertEqual(''.join(f'{v:08b}' for v in adaptive),
                                     bits[:start-1]+'0'+bits[start:])
                native = packet(TILE2, i, ac=True, motion=motion)
                self.assertTrue(native.endswith(header + TILE2))
                self.assertEqual(native == packet(TILE2, i, ac=True), i == 0 or not motion)
        for module, profile in product((cam8.np, None), cam8.MOTION_PROFILES):
            with self.subTest(profile=profile), patch.object(cam8,'np',module):
                parser = cam8.Parser()
                for i, (a,b) in enumerate(((0,0), (1,1), (0,2), (1,0), (2,1))):
                    flags = int(a==0) | int(b==0)<<2
                    item = parser.parse(change(wire(i, flags), 60, 'I', profile), i)
                    self.assertEqual(item.profile, profile)
                    self.assertEqual(item.av2.packet, packet(TILE2, b, ac=True, motion=True,
                                                           adaptive=profile == 0x80380750))
                    self.assertEqual(item.av1.packet, av1_header(i,129,key=a==0)[12:]+TILE1)

    def test_profile_change_rejected_even_on_new_keys(self):
        for first, other in permutations(cam8.PROFILES, 2):
            parser = cam8.Parser()
            parser.parse(change(wire(), 60, 'I', first), 0)
            for flags in (0, 5):
                with self.assertRaisesRegex(cam8.PairingError, 'profile changed'):
                    parser.parse(change(wire(1, flags), 60, 'I', other), 1)
            self.assertEqual(parser.parse(change(wire(2, 5), 60, 'I', first), 2).profile, first)

    def test_recorded_profile(self):
        rows = [{}, {}]
        data = dict(rows={'AV02': rows})
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            cam8.recorded_profile(dict(data, source='J31 cam8 FPGA'))
        self.assertEqual(cam8.recorded_profile(dict(data, source='cam8 Verilator')), cam8.PROFILE)
        for profile in (cam8.PROFILE, cam8.PROFILE_MOTION):
            data['profile'] = profile
            self.assertEqual(cam8.recorded_profile(data), profile)
        for profile in cam8.BURST_PROFILES:
            data['profile'] = profile
            with self.assertRaisesRegex(ValueError, 'profiles disagree'):
                cam8.recorded_profile(data)
        for profile in cam8.PROFILES:
            data['profile'] = profile
            rows[:] = [dict(profile=profile), dict(profile=profile)]
            self.assertEqual(cam8.recorded_profile(data), profile)
            rows[1]['profile'] ^= 0x100
            with self.assertRaisesRegex(ValueError, 'profiles disagree'):
                cam8.recorded_profile(data)

    def test_geometry_profiles_and_flags(self):
        base = wire()
        for offset,fmt,value in (
            (16,'I',200000000), (20,'I',7), (20,'I',13), (20,'I',0x80000005),
            (24,'I',3290001), (28,'I',42011), (32,'4s',b'CPR7'), (36,'H',7),
            (38,'H',56), (40,'I',0), (40,'I',128), (44,'I',0), (44,'I',385),
            (48,'I',3000001), (52,'I',42481), (56,'I',3110400),
            (60,'I',0x00380350), (60,'I',0x80380250), (60,'I',0x80380351), (60,'I',0x80380480),
            (60,'I',0x80380580), (60,'I',0x80380680), (60,'I',0x80380780), (60,'I',0x80380850)
        ):
            with self.subTest(offset=offset,value=value), self.assertRaises(cam8.PairingError):
                cam8.Parser().parse(change(base,offset,fmt,value),0)

    def test_record_count_tags_and_padding(self):
        for module in (cam8.np, None):
            with patch.object(cam8,'np',module):
                for buf in (wire()[136:], wire()[:-1], wire()+bytes(136),bytearray()):
                    with self.assertRaises(cam8.PairingError):
                        cam8.Parser().parse(buf,0)
                for offset in (0,7,136,16*136,16*136+7, -64-1, -64-136-1, -64-272-1):
                    # Last records before the footer are AV2, AV1, raw.
                    bad = wire()
                    bad[offset] ^= 1
                    with self.subTest(offset=offset), self.assertRaises(cam8.PairingError):
                        cam8.Parser().parse(bad,0)

    def test_slot_limits(self):
        for size in (1,127,128,129,16384):
            pic = cam8.Parser().parse(wire(one=b'A'*size,two=b'B'*size),0)
            self.assertEqual(pic.av2.packet,packet(b'B'*size,0,ac=True))
            self.assertEqual(pic.av1.packet,av1_header(0,size)[12:]+b'A'*size)
        maximum = wire(one=bytes(3313*128),two=bytes(389999))
        self.assertEqual(len(maximum),4194304)
        self.assertEqual(cam8.Parser().parse(maximum,0).av2.tile_bytes,389999)
        for item in (maximum+bytes(136),wire(two=bytes(390000))):
            with self.assertRaises(cam8.PairingError):
                cam8.Parser().parse(item,0)

    def test_reference_loss_is_atomic(self):
        for flags in (0,1,4):
            with self.assertRaisesRegex(cam8.PairingError,'keyframe'):
                cam8.Parser().parse(wire(flags=flags),0)
        for malformed in (wire(0,0),wire(2,0),change(wire(1,0),8,'Q',TICK),
                          wire(1,8),change(wire(1,0),60,'I',0)):
            parser = cam8.Parser()
            parser.parse(wire(),0)
            with self.assertRaises(cam8.PairingError):
                parser.parse(malformed,0)
            # A subsequent key of just one codec cannot recover the pair.
            for flags in (1,4,0):
                with self.assertRaisesRegex(cam8.PairingError,'keyframe'):
                    parser.parse(wire(3,flags),0)
            self.assertTrue(parser.parse(wire(4),0).av2.key)

    def test_refresh_deadline_per_codec(self):
        for one_key in (1,4):
            parser = cam8.Parser()
            buf = wire()
            for i in range(121):
                struct.pack_into('<QQ',buf,len(buf)-64,ID+i,TICK+i*6249107)
                struct.pack_into('<I',buf,len(buf)-44,5 if i==0 else one_key)
                if i<120:
                    frame = parser.parse(buf,0)
                    self.assertEqual(max(frame.av1.index,frame.av2.index),i)
                else:
                    with self.assertRaisesRegex(cam8.PairingError,'interval'):
                        parser.parse(buf,0)

    def test_driver_status_and_length(self):
        payload = wire()
        device = SimpleNamespace(output=payload,capacity=len(payload))
        for status, code, size in ((0,0,len(payload)), (2,1,len(payload)),
                                   (2,0,127), (2,0,len(payload)+1)):
            with self.assertRaises(cam8.PairingError):
                cam8.Camera.payload(device,SimpleNamespace(status=status,error_code=code,output_bytes=size))
        job = SimpleNamespace(status=2,error_code=0,output_bytes=len(payload))
        self.assertTrue(cam8.Camera.payload(device,job).readonly)

    def test_queue_and_wrong_image(self):
        with TemporaryDirectory() as tmp, patch.object(cam8,'Camera') as driver:
            path = Path(tmp)/'mock'
            path.touch()
            codec = driver.return_value
            codec.queue_depth = 2
            codec.capacity = 4194304
            codec.pair_packer = None
            for old in (b'cam6',b'cam7'):
                codec.input_format = int.from_bytes(old,'little')
                with self.assertRaises(cam8.PairingError):
                    list(cam8.camera(2,device=path))
            codec.reset.assert_not_called()
            codec.input_format = int.from_bytes(b'cam8','little')
            codec.enqueue.return_value = (0,0)
            codec.reap.side_effect = [(1,100+i,SimpleNamespace(result_tag=i,result_pts=i),
                                       wire(i,5 if i==0 else 0)) for i in range(3)]
            pictures = list(cam8.camera(3,device=path))
            self.assertEqual([p.completed_ns for p in pictures],[100,101,102])
            self.assertEqual([c.args for c in codec.enqueue.call_args_list],
                             [(b'cam8',i,i,None) for i in range(3)])
            for tag,pts in ((1,0),(0,1)):
                codec.reap.side_effect = [(1,100,SimpleNamespace(result_tag=tag,result_pts=pts),wire())]
                with self.assertRaisesRegex(cam8.PairingError,'Out-of-order'):
                    list(cam8.camera(1,device=path))


if __name__ == '__main__':
    unittest.main()
