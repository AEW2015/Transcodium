"""Verify ordered capture when an output write blocks or fails."""

import csv
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))
import capture


class CaptureWriterTest(unittest.TestCase):
    def run_capture(self, output, write, released=None, output_codec=None):
        data = b"\x00\x00\x00\x08icpf"
        manifest = {
            "input_codec": "prores", "time_base": [1, 30],
            "input_sha256": hashlib.sha256(data).hexdigest(),
            "access_units": [{"pts": 0, "offset": 0, "size": len(data)}],
        }
        if output_codec is not None:
            manifest["output_codec"] = output_codec
        codec = SimpleNamespace(signature=0x53435003, queue_depth=2, input_format=0x66706369,
                                input_capacity=196608, capacity=196608, pair_packer=None,
                                reset=lambda: None)

        def results(*_):
            for tag in range(48):
                if released is not None and tag == 20:
                    released.set()
                completion = SimpleNamespace(output_bytes=1, result_tag=tag, result_pts=tag,
                                             flags=1, status=2, error_code=0, cycles=100)
                now = capture.time.monotonic_ns()
                yield (tag, 0, 0, len(data), now, now, now, now, completion, bytes([tag]))

        with patch.object(capture, "queued_results", results), patch.object(capture, "write_capture_record", write):
            return capture.capture(codec, manifest, data, output, 48, 0, False,
                                   observe_host=True, writer_queue=32)

    def test_reap_keeps_running_during_write(self):
        write = capture.write_capture_record
        released = Event()

        def delayed(stream, rows, record, *rest):
            if record[0] == 4:
                self.assertTrue(released.wait(2), "reap stopped while the writer queue had room")
            write(stream, rows, record, *rest)

        with TemporaryDirectory() as directory:
            output = Path(directory) / "capture"
            report = self.run_capture(output, delayed, released)
            self.assertEqual(report["writer_queue"], 32)
            self.assertEqual((output / "capture.obu").read_bytes(), bytes(range(48)))
            with (output / "packets.csv").open(newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([int(row["tag"]) for row in rows], list(range(48)))
            self.assertTrue(all(int(row["complete_ns"]) <= int(row["sink_begin_ns"]) <=
                                int(row["sink_done_ns"]) for row in rows))

    def test_failure_stops_capture_output_at_failed_record(self):
        write = capture.write_capture_record

        def fail(stream, rows, record, *rest):
            if record[0] == 2:
                raise OSError("directed output failure")
            write(stream, rows, record, *rest)

        with TemporaryDirectory() as directory:
            output = Path(directory) / "capture"
            with self.assertRaisesRegex(OSError, "directed output failure"):
                self.run_capture(output, fail)
            self.assertEqual((output / "capture.obu").read_bytes(), bytes(range(2)))
            self.assertFalse((output / "run.json").exists())

    def test_manifest_selects_output_filename(self):
        for codec, suffix in (("av1", "obu"), ("h264", "h264"), ("hevc", "hevc")):
            with self.subTest(codec=codec), TemporaryDirectory() as directory:
                output = Path(directory) / "capture"
                report = self.run_capture(output, capture.write_capture_record, output_codec=codec)
                expected_filename = f"capture.{suffix}"
                self.assertEqual(report["output_codec"], codec)
                self.assertEqual(report["output_file"], expected_filename)
                self.assertEqual((output / expected_filename).read_bytes(), bytes(range(48)))

    def test_unknown_output_codec_fails_before_capture(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "capture"
            with self.assertRaisesRegex(ValueError, "unsupported output codec"):
                self.run_capture(output, capture.write_capture_record, output_codec="unknown")
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
