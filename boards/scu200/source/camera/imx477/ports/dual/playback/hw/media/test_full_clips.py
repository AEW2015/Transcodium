"""Fast checks with in-memory frames. Run from playback/hw via unittest media.test_full_clips."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from . import full_clips as src


class FrameTests(unittest.TestCase):
    def test_planes_pad_and_packing(self):
        y = np.arange(1920 * 1080, dtype="u1")
        uv = np.arange(960 * 540, dtype="u1").reshape(540, 960)
        v = 255 - uv
        data = y.tobytes() + uv.tobytes() + v.tobytes()
        pad = src._padded(data)
        self.assertEqual(len(pad), src.FRAME_BYTES["padded"])
        offset = 0
        for plane, rows, width in ((y, 8, 1920), (uv, 4, 960), (v, 4, 960)):
            end = offset + plane.size
            self.assertEqual(pad[offset:end], plane.tobytes())
            offset = end + rows * width
            self.assertEqual(pad[end:offset], bytes([128]) * (rows * width))
        scratch = np.empty((1080, 960, 4), dtype="u1")
        packed = src._pack(data, scratch)
        scratch.fill(0)
        self.assertEqual(len(packed), src.FRAME_BYTES["yuyv"])
        self.assertEqual(packed[::2], y.tobytes())
        self.assertEqual(packed[1::4], uv.repeat(2, axis=0).tobytes())
        self.assertEqual(packed[3::4], v.repeat(2, axis=0).tobytes())

    def test_extra_truncated_error_and_abort(self):
        path = Path(__file__)
        clip = dict(filename=path.name, bytes=path.stat().st_size,
                    sha256=sha256(path.read_bytes()).hexdigest())
        with (patch.dict(src.MANIFEST, sample=clip), patch.dict(src.FRAME_COUNTS, sample=1),
              patch.dict(src.FRAME_BYTES, i420=4), patch.object(src.subprocess, "Popen") as spawn):
            proc = spawn.return_value.__enter__.return_value
            proc.poll.return_value = None
            for data, error in [(b"abc", "truncated"), (b"abcde", "longer"), (b"abcd", "ffmpeg")]:
                proc.stdout = BytesIO(data)
                proc.wait.return_value = 1
                with self.assertRaisesRegex(RuntimeError, error):
                    list(src._decode("sample", path.parent))
            proc.kill.reset_mock()
            proc.stdout = BytesIO(b"abcd")
            frames = src._decode("sample", path.parent)
            self.assertEqual(next(frames), b"abcd")
            frames.close()
            proc.kill.assert_called_once()

    def test_digest_at_exhaustion(self):
        with (patch.object(src, "_decode", return_value=iter([b"data"])),
              patch.dict(src.FRAME_COUNTS, sample=1), patch.dict(src.EXPECTED, sample={"i420": "wrong"})):
            frames = src.iter_frames("sample", layout="i420")
            self.assertEqual(next(frames), b"data")
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                next(frames)


if __name__ == "__main__":
    unittest.main()
