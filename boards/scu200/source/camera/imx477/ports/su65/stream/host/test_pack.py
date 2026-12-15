"""Check frame boundaries and sizes without requiring a decoder."""
import io
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pack


# Header bytes from the single-tile, Q80 native camera profile.
PREFIX = bytes.fromhex("12000a0b00000042abbfc3f000002032")
KEY = bytes.fromhex("120efe086f7fea00000020")


class TestPack(unittest.TestCase):
    def test_sizes(self):
        for size, leb in [(127, "7f"), (128, "8001"), (16383, "ff7f"), (16384, "808001"),
                          (2097152, "80808001")]:
            with self.subTest(size=size):
                header = pack.frame_header(23, size - len(KEY))
                self.assertEqual(header[12:], PREFIX + bytes.fromhex(leb) + KEY)
                self.assertEqual(struct.unpack("<IQ", header[:12]),
                                 (len(PREFIX) + len(leb)//2 + size, 23))

    def test_stream(self):
        out = io.BytesIO()
        for pts in range(2):
            pack.write_frame(out, pts, [b"\x80", b"\x12\x00"])
        packet = PREFIX + bytes.fromhex("8e80808000") + KEY + b"\x80\x12\x00"
        self.assertEqual(out.getvalue(), b"".join(
            struct.pack("<IQ", len(packet), pts) + packet for pts in range(2)))

    def test_bad_sizes(self):
        for size in [-1, 0, 2**32 - 12, 2**32]:
            with self.assertRaises(ValueError):
                pack.frame_header(0, size)
        for expected in [None, 10]:
            with self.assertRaises(ValueError):
                pack.write_frame(io.BytesIO(), 0, [], expected)

    def test_aborted_stream(self):
        def failed_tile():
            yield b"partial"
            raise RuntimeError("frame lost")

        out = io.BytesIO()
        pack.write_frame(out, 0, [b"\x80"])
        previous = out.getvalue()
        with self.assertRaisesRegex(RuntimeError, "frame lost"):
            pack.write_frame(out, 1, failed_tile())
        self.assertEqual(out.getvalue(), previous)
        self.assertEqual(out.tell(), len(previous))

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            dest, tile = Path(tmp)/"two.ivf", Path(tmp)/"one.tile"
            tile.write_bytes(b"\x80")
            cmd = [sys.executable, pack.__file__, dest, tile, tile]
            subprocess.run(cmd, check=True)
            header = bytes.fromhex("444b4946 0000 2000 41563031 8007 4004 "
                                   "1e000000 01000000 02000000 00000000")
            packet = PREFIX + b"\x0c" + KEY + b"\x80"
            self.assertEqual(dest.read_bytes(), header + b"".join(
                struct.pack("<IQ", len(packet), pts) + packet for pts in range(2)))
            bad = Path(tmp)/"bad.ivf"
            tile.write_bytes(b"")
            result = subprocess.run([sys.executable, pack.__file__, bad, tile], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(bad.exists())


if __name__ == "__main__":
    unittest.main()
