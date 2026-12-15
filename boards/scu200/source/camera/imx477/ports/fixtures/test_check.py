"""Small synthetic checks. No recordings or external programs are required."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check import IVF_FRAME, IVF_HEADER, read_i420, sha, validate_ivf


class OfflineInputs(unittest.TestCase):
    def test_all_padded_planes(self):
        picture = bytearray()
        offsets = []
        for pitch, value in ((1920, 70), (960, 90), (960, 125)):
            picture.extend(bytes([value]) * (pitch * (1080 if pitch == 1920 else 540)))
            offsets.append(len(picture))
            picture.extend(b"\x80" * (pitch * (8 if pitch == 1920 else 4)))
        with TemporaryDirectory() as directory:
            frame = Path(directory) / "padded.i420"
            frame.write_bytes(picture)
            self.assertEqual(read_i420(frame, 1), sha(picture))
            for index in offsets:
                with self.subTest(index=index), self.assertRaisesRegex(ValueError, "padding"):
                    picture[index] = 0
                    frame.write_bytes(picture)
                    picture[index] = 128
                    read_i420(frame, 1)

    def test_trailing_bytes_fail_before_decode(self):
        header = IVF_HEADER.pack(b"DKIF", 0, 32, b"AV01", 1920, 1088, 30, 1, 1, 0)
        with TemporaryDirectory() as directory:
            movie = Path(directory) / "test.ivf"
            movie.write_bytes(header + IVF_FRAME.pack(1, 0) + bytes(2))
            with self.assertRaisesRegex(ValueError, "trailing IVF"):
                validate_ivf(movie, 1920, 1088, [0], [1], 30, "unused")


if __name__ == "__main__":
    unittest.main()
