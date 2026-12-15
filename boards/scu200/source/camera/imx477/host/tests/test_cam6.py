"""Offline camera adapter tests, independent of the FPGA and the camera kernel."""
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cam6 import parse_av1, parse_cpr6, PairingError, CameraProfile


class Cam6Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Generate distinct Y, U and V words and neutral bottom rows.
        words, y, u, v = bytearray(), bytearray(), bytearray(), bytearray()
        for row in range(540):
            even = struct.pack('<I', row) * 480
            y0, y1, cb, cr = (struct.pack('<I', row + offset)
                              for offset in (540, 1080, 1620, 2160))
            words += even + (y0 + y1 + cb + cr) * 240
            y += even + (y0 + y1) * 240
            u += cb * 240
            v += cr * 240
        pad = b'\x80' * (960 * 4)
        cls.expected = bytes(y + pad * 4 + u + pad + v + pad)
        words += pad * 6
        cls.raw_records = b''.join(struct.pack('<Q128s', 0, words[p:p+128])
                                   for p in range(0, len(words), 128))

    def wire(self, tile=bytes(range(129)), flags=1, tag=56):
        footer = struct.pack('<QQII8x4sHHIIHHHHII', 2**32+5, 2**34+17, 187500000, flags,
                             b'CPR6', 6, 64, len(tile), 3133440, 1920, 1080, 1088, tag, 32768, 0)
        first = struct.pack('<Q128s', 1, tile[:128])
        final = b''.join(struct.pack('<Q128s', 1, tile[i:i+128]) for i in range(128, len(tile), 128))
        return self.raw_records[:136] + first + self.raw_records[136:] + final + footer

    def test_av1_only_native_packets_match_both_profiles(self):
        for tag in (56, 0x8038):
            for key, size in ((True, 37224), (False, 128), (False, 129), (True, 1)):
                with self.subTest(tag=tag, key=key, size=size):
                    tile = bytes((i * 3) % 251 for i in range(size))
                    wire = bytearray(self.wire(tile, flags=int(key), tag=tag))
                    adaptive = tag == 0x8038
                    _, paired = parse_cpr6(wire, 2, adaptive=adaptive)
                    actual = parse_av1(memoryview(wire))
                    self.assertIs(actual[2], key)
                    self.assertIs(actual[3], adaptive)
                    self.assertIsInstance(actual[4], bytes)
                    wire[144] ^= 1  # DMA storage may be reused immediately.
                    self.assertEqual(actual, (2**32+5, 2**34+17, key, adaptive, paired.payload))

    def test_av1_only_skips_pixels_but_checks_every_record_tag(self):
        wire = bytearray(self.wire())
        wire[-64-136-1] = 0  # Bad raw padding is irrelevant to the AV1 packet.
        with self.assertRaisesRegex(PairingError, 'I420 padding'):
            parse_cpr6(wire, 0)
        with patch('cam6._planar', side_effect=AssertionError('Unnecessary raw conversion')):
            packet = parse_av1(wire)
            with patch.dict(sys.modules, {'numpy': None}):
                self.assertEqual(packet, parse_av1(wire))
                for offset, value in [(7, 1), (0, 1), (136, 0), (-65, 1)]:
                    damaged = wire.copy()
                    damaged[offset] = value
                    with self.assertRaises(PairingError):
                        parse_av1(damaged)
        for offset, value in [(7, 1), (0, 1), (136, 0), (-65, 1), (-64+20, 4)]:
            with self.subTest(offset=offset), self.assertRaises(PairingError):
                damaged = wire.copy()
                damaged[offset] = value
                parse_av1(damaged)

    def test_av1_only_checks_dma_bound_and_profile(self):
        for wire in [b'short', self.wire(flags=3), self.wire(flags=2),
                     self.wire(tag=0x8039), self.wire(tile=b''), self.wire()[:-1]]:
            with self.assertRaises(PairingError):
                parse_av1(wire)
        # A 4 MiB DMA slot can hold 6,360 tile records in addition to I420.
        largest = bytes(6360 * 128)
        self.assertTrue(parse_av1(self.wire(largest))[4].endswith(largest))
        with self.assertRaisesRegex(PairingError, 'DMA slot'):
            parse_av1(self.wire(largest + b'\x00'))

    def test_key_converts_isp_order_and_wraps_one_tile(self):
        raw, av1 = parse_cpr6(self.wire(), 3)
        self.assertTrue(raw.payload == self.expected)
        for item in (raw, av1):
            self.assertEqual((item.epoch, item.frame_id, item.timestamp, item.timestamp_hz),
                             (3, 2**32+5, 2**34+17, 187500000))
        self.assertEqual((raw.stream, av1.stream), ('raw', 'av1'))
        header = bytes.fromhex('1200 0a0b00000042abbfc3f0000020 32 8c01 120efe086f7fea00000020')
        self.assertEqual(av1.payload, header + bytes(range(129)))

    def test_inter_aligned_tile_has_no_extra_record(self):
        tile = bytes(range(128))
        wire = self.wire(tile, flags=0)
        _, av1 = parse_cpr6(wire, 0)
        header = bytes.fromhex('1200 32 9001 38000000083bf821b82ffd4000000200')
        self.assertEqual(av1.payload, header + tile)
        with self.assertRaises(PairingError):
            parse_cpr6(wire[:-64] + struct.pack('<Q128s', 1, b'') + wire[-64:], 0)

    def test_pattern_requires_explicit_opt_in(self):
        wire = self.wire(flags=3)
        with self.assertRaisesRegex(PairingError, 'test pattern'):
            parse_cpr6(wire, 0)
        raw, _ = parse_cpr6(wire, 0, allow_pattern=True)
        self.assertTrue(raw.payload == self.expected)

    def test_adaptive_profile_requires_explicit_selection(self):
        original = self.wire()
        trial = bytearray(original)
        struct.pack_into('<H', trial, len(trial)-64+54, 0x8038)
        with self.assertRaises(PairingError):
            parse_cpr6(trial, 3)
        with self.assertRaises(PairingError):
            parse_cpr6(original, 3, adaptive=True)
        self.assertEqual(parse_cpr6(original, 3), parse_cpr6(trial, 3, adaptive=True))

    def test_profile_locked_for_complete_recording(self):
        normal = self.wire()
        trial = bytearray(normal)
        struct.pack_into('<H', trial, len(trial)-64+54, 0x8038)
        for first, other, value in ((normal, trial, False), (trial, normal, True)):
            receiver = CameraProfile()
            with self.assertRaises(PairingError):
                receiver(b'bad', 1)
            receiver(first, 1)
            self.assertIs(receiver.adaptive, value)
            with self.assertRaises(PairingError):
                receiver(other, 1)

    def test_malformed_wire_data(self):
        good = self.wire()
        with self.assertRaises(PairingError):
            parse_cpr6(good[:40], 0)
        for offset in (16, 24, 32, 36, 38, 44, 48, 50, 52, 54, 56, 60):
            damaged = bytearray(good)
            damaged[-64+offset] ^= 1
            with self.subTest(footer_offset=offset):
                with self.assertRaises(PairingError):
                    parse_cpr6(damaged, 0)
                with self.assertRaises(PairingError):
                    parse_av1(damaged)
        for offset, value in [(0, 1), (7, 1), (-64-136-1, 0), (-65, 1), (-64+20, 4)]:
            with self.subTest(offset=offset), self.assertRaises(PairingError):
                damaged = bytearray(good)
                damaged[offset] = value
                parse_cpr6(damaged, 0)


if __name__ == '__main__':
    unittest.main()
