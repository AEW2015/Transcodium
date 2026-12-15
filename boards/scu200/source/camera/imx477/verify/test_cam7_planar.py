"""Offline CPR7 planar extraction against the original camera word converter."""
from pathlib import Path
from random import Random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'host'))
import cam6
import cam7
from av2_packet import packet


def patterned_words():
    """Distinct lines and U/V bytes expose swaps and sample misalignment."""
    source = bytearray()
    for row in range(540):
        source.extend(bytes([row % 256])*1920)
        source.extend(bytes((row+x) % 256 for x in range(16))*240)
    source.extend(b'\x80'*(cam7.RAW_BYTES-len(source)))
    return source


def completion(words, tile, layout=3):
    """Alternate tile record locations across raw data, including padding."""
    count = (len(tile)+127)//128
    total = count + cam7.RAW_RECORDS
    locations = {i*(total-1)//max(1, count-1) for i in range(count)}
    raw_at, tile_at = [], []
    result = bytearray()
    for i in range(total):
        tag = int(i in locations)
        offsets, source = (tile_at, tile) if tag else (raw_at, words)
        offset = len(offsets)*128
        offsets.append(len(result)+8)
        result.extend(cam7.RECORD.pack(tag, source[offset:offset+128]))
    result.extend(cam7.FOOTER.pack(1, 9, cam7.TICKS, cam7.KEY, 100, 200,
                                  b'CPR7', 7, cam7.FOOTER.size, len(tile),
                                  cam7.RAW_BYTES, 1920, 1080, 1088, layout, 80, 0))
    return result, raw_at, tile_at


class PlanarTest(unittest.TestCase):
    def check_frame(self, words, tile, layout):
        expected = cam6._planar(words)
        payload, _, _ = completion(words, tile, layout)
        frames = []
        for module in (cam7.np, None):
            with patch.object(cam7, 'np', module):
                parser = cam7.Parser(paired=True)
                frames.append(parser.parse(memoryview(payload).toreadonly(), 0))
                preview = cam7.Parser(paired=False).parse(payload, 0)
                self.assertIsNone(preview.raw)
                self.assertEqual(preview.packet, frames[-1].packet)
        # The DMA slot can be reused immediately after parsing.
        payload[:] = bytes(len(payload))
        for frame in frames:
            self.assertIsInstance(frame.raw, bytes)
            self.assertEqual(frame.raw, expected)
            self.assertEqual(frame.packet, packet(tile, 0, ac=layout == 3))

    def test_row_pairs(self):
        words = patterned_words()
        for layout, size in ((2, 1), (3, 128), (3, 129), (3, 72238)):
            with self.subTest(layout=layout, tile_bytes=size):
                self.check_frame(words, Random(size).randbytes(size), layout)

    def test_random_visible_planes(self):
        rng = Random(477)
        words = rng.randbytes(cam7.VISIBLE_BYTES) + b'\x80'*(cam7.RAW_BYTES-cam7.VISIBLE_BYTES)
        self.check_frame(words, rng.randbytes(389998), 3)

    def assert_invalid(self, payload):
        for module in (cam7.np, None):
            with patch.object(cam7, 'np', module), self.assertRaises(cam7.PairingError):
                cam7.Parser(paired=True).parse(payload, 0)

    def test_plane_tail_corruption(self):
        words = patterned_words()
        payload, raw_at, _ = completion(words, b'x'*22103)
        for i in (cam7.VISIBLE_BYTES, cam7.VISIBLE_BYTES+15360,
                  cam7.VISIBLE_BYTES+19200, cam7.RAW_BYTES-1):
            with self.subTest(byte=i):
                bad = words.copy()
                bad[i] ^= 1
                with self.assertRaises(cam7.PairingError):
                    cam6._planar(bad)
                altered = payload.copy()
                altered[raw_at[i//128]+i%128] ^= 1
                self.assert_invalid(altered)

    def test_record_integrity(self):
        payload, raw_at, tile_at = completion(patterned_words(), b'x'*129)
        for offset in (raw_at[15]-8, raw_at[-1]-1, tile_at[0]-8, tile_at[1]+1):
            with self.subTest(byte=offset):
                bad = payload.copy()
                bad[offset] ^= 1
                self.assert_invalid(bad)
        self.assert_invalid(payload[cam7.RECORD.size:])
        self.assert_invalid(payload[:-1])

    @unittest.skipIf(cam7.np is None, 'NumPy unavailable')
    def test_numpy_does_not_call_fallback(self):
        payload, _, _ = completion(patterned_words(), b'tile')
        with patch.object(cam7, '_planar', side_effect=AssertionError('unexpected fallback')):
            picture = cam7.Parser(paired=True).parse(payload, 0)
            self.assertEqual(len(picture.raw), cam7.RAW_BYTES)


if __name__ == '__main__':
    unittest.main()
