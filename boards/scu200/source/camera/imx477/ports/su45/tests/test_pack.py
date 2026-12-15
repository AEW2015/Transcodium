"""Check frame boundaries and sizes without requiring a decoder."""
import io
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
import pack


# Header bytes from the single-tile, Q80 native camera profile.
PREFIX = bytes.fromhex("12000a0b00000042abbfc3f000002032")
KEY = bytes.fromhex("120efe086f7fea00000020")
# Original inter header with all refresh_frame_flags bits cleared.
INTER = bytes.fromhex("38020000083bf821b82ffd4000000200")
ANCHOR = INTER[:1] + b"\x00" + INTER[2:]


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

    def test_inter_headers(self):
        data = b"\x80" * 112
        for known, leb in [(True, "8001"), (False, "8081808000")]:
            with self.subTest(known=known):
                out = io.BytesIO()
                pack.write_frame(out, 11, [data[:50], data[50:]],
                                 len(data) if known else None, key=False)
                packet = bytes.fromhex("120032" + leb) + ANCHOR + data
                self.assertEqual(out.getvalue(), struct.pack("<IQ", len(packet), 11) + packet)
                self.assertEqual(pack.frame_header(11, len(data), not known, key=False),
                                 out.getvalue()[:-len(data)])

    def test_anchor_cadence(self):
        with TemporaryDirectory() as tmp:
            tile = Path(tmp)/"one.tile"
            tile.write_bytes(b"\x80")
            for mode, keys, extra in [("periodic", {0, 30, 60}, []),
                                      ("recovery", {0, 1, 4}, ["--keys", "0,1,4"])]:
                dest = Path(tmp)/f"{mode}.ivf"
                subprocess.run([sys.executable, pack.__file__, "--anchor", *extra,
                                dest, *([tile]*61)], check=True)
                with dest.open("rb") as stream:
                    self.assertEqual(stream.read(32), pack.ivf_header(61))
                    for i in range(61):
                        packet = ((PREFIX + b"\x0c" + KEY) if i in keys else
                                  (bytes.fromhex("12003211") + ANCHOR)) + b"\x80"
                        self.assertEqual(stream.read(12), struct.pack("<IQ", len(packet), i))
                        self.assertEqual(stream.read(len(packet)), packet)
                    self.assertFalse(stream.read(1))

    def test_invalid_key_lists(self):
        with TemporaryDirectory() as tmp:
            dest, tile = Path(tmp)/"bad.ivf", Path(tmp)/"one.tile"
            tile.write_bytes(b"\x80")
            for keys in ("", "1", "0,3", "0,1,1", "0,2,1", "0,x"):
                with self.subTest(keys=keys):
                    result = subprocess.run([sys.executable, pack.__file__, "--anchor",
                                             "--keys", keys, dest, tile, tile, tile],
                                            capture_output=True)
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(dest.exists())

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
