#!/usr/bin/env python3
"""Compare the streaming scorer with the original adapt30/q128 town and coast files."""
from functools import partial
from itertools import islice
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import score
from media.full_clips import MANIFEST, SOURCE, iter_frames


def offset_frames(start, *args, **kwargs):
    # Only the historic simulation uses a nonzero offset. Hardware starts at zero.
    frames = iter_frames(*args, **kwargs)
    try:
        yield from islice(frames, start, None)
    finally:
        frames.close()


class ScoreTests(unittest.TestCase):
    def prepare(self, scene="town"):
        tmp = TemporaryDirectory(dir=HERE, prefix="score-")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.fixture = SOURCE.parent/"adapt30/q128"/scene
        self.window = MANIFEST["tests"][scene]
        self.capture = json.loads((self.fixture/"capture.json").read_text())
        self.capture["scene"] = self.window["clip"]
        for codec in ("AV01", "AV02"):
            (self.folder/f"{codec}.ivf").symlink_to(self.fixture/f"{codec}.ivf")
        self.file = self.folder/"capture.json"

    def test_town(self):
        self.prepare()
        self.compare_scores()

    def test_inter(self):
        self.prepare("coast-fast")
        self.assertTrue(all(any(not row["key"] for row in rows) for rows in self.capture["rows"].values()))
        self.compare_scores()

    def compare_scores(self):
        self.file.write_text(json.dumps(self.capture))
        baseline = json.loads((self.fixture/"results.json").read_text())
        with patch.object(score.media, "iter_frames", partial(offset_frames, self.window["start"])):
            result = score.score(self.folder)
        self.assertEqual(result, json.loads((self.folder/"results.json").read_text()))
        self.assertFalse(result["full_clip"])
        for codec in ("AV01", "AV02"):
            for field in ("frames", "native_bytes", "peak_bytes", "key_indices", "mbps_at_30fps",
                          "mean_vmaf", "p05_vmaf", "min_vmaf", "worst_index", "frames_above_90",
                          "model", "vmaf_version", "decoder_sha256", "decoded_visible_sha256",
                          "visible_sha256", "reference_sha256", "ivf_sha256"):
                self.assertEqual(result[codec][field], baseline[codec][field], f"{codec} {field}")
            actual = json.loads((self.folder/codec/"scores.json").read_text())
            previous = json.loads((self.fixture/codec/"scores.json").read_text())
            self.assertEqual(actual["frames"], previous["frames"])
            print(codec, "matched", result[codec]["frames"], "mean", result[codec]["mean_vmaf"])

    def test_misaligned_source(self):
        self.prepare()
        self.file.write_text(json.dumps(self.capture))
        with self.assertRaisesRegex(ValueError, "Reference hash mismatch at 0"):
            score.score(self.folder)
        self.assertFalse((self.folder/"results.json").exists())

    def test_wrong_packet(self):
        self.prepare()
        self.capture["rows"]["AV02"][1]["packet_sha256"] = "corrupted"
        self.file.write_text(json.dumps(self.capture))
        with self.assertRaisesRegex(ValueError, "Bad AV02 packet at 1"):
            score.score(self.folder)
        self.assertFalse((self.folder/"results.json").exists())


if __name__ == "__main__":
    unittest.main()
